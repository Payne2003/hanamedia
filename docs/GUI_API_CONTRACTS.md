# Hợp đồng API giữa GUI và backend (M0)

Baseline: commit `cb60f1c`. Qt client (M1+) phải gọi **đúng các route này qua HTTP loopback**, giống bản web. Không gọi thẳng vào `Store` hay `Engine`, không nới lỏng cổng kiểm tra.

## 1. Vận chuyển và xác thực (bắt buộc giữ nguyên)

| Mục | Quy tắc | Nguồn |
|---|---|---|
| Địa chỉ | `server.origin` (loopback, mặc định cổng 8765) | `app.py` AppServer |
| GET | Header `Host` phải bằng netloc của origin. `Sec-Fetch-Site` hoặc không có, hoặc là `same-origin`/`none` | `app.py:680-684` |
| POST/PATCH/DELETE | Thêm `Origin: <server.origin>` và `X-Runner-Key: <key>` | `app.py:685-689` |
| Lấy key | `GET /api/state` → trường `key`. Chỉ giữ trong bộ nhớ. Khi nhận 403 có câu "Mở tool tại địa chỉ" thì gọi lại `/api/state` để lấy key mới rồi thử lại **một lần** | `app.py:736`, `web/app.js:37-40` |
| Body | `Content-Type: application/json`. Ngoại lệ: upload nhị phân (`/api/media/upload`, `/api/production/sounds/upload`… dùng header `X-*-Name`) | `app.py:1518-1523` |
| Lỗi | JSON `{"error": "..."}`, mã 400/403/404. Mã 403 kèm `"license": true` nghĩa là bị chặn bởi bản quyền | `app.py:602-612` |
| Cổng bản quyền | `create_jobs` / `upload_media` theo `JOB_PATHS`, `MEDIA_PATHS` | `app.py:583-600` |

**Quy tắc cho Qt:**
- Một lớp `ApiClient` duy nhất lo việc gửi header.
- Key không ghi ra đĩa, không ghi log.
- Không tự gửi lại thao tác tốn tiền: `/api/start`, `/api/retry`, `/api/jobs/rerun`, `/api/veo/*`, `/api/skills/` thuộc `ENGINE_ACTIONS`. Khi lỗi thì chỉ báo cho người dùng.
- Không đổi `Handler.allowed()`.

## 2. Snapshot trạng thái `GET /api/state` (`app.py:729-764`)

Các trường: toàn bộ `store.snapshot()`, cộng thêm `engine`, `muse_proxy*`, `key`, `app_version`, `license{state,message,allowed,enforced,role,name,expires,days_left,issuer,issuer_mode,online_check,checked_at,check_error,updated_at,update_note,machine,request_code}`, `update{supported,available,latest,phase,progress,error}`, `theme`, `support`, `community`, `shared_account{enabled,profile,login_open,profile_used}`, `content{version,support,api,plugin,chatgpt_api,web,chatgpt,review}`.

Bản web poll route này mỗi 2 giây (`web/app.js:1582`). Qt dùng view-model `AppState` dựng từ snapshot này.

## 3. API động (dispatcher theo prefix)

| Prefix | Hàm xử lý | Phân quyền |
|---|---|---|
| `/api/license/*` | `Handler.license_action` `app.py:614` | Theo chủ sổ (`manager`) |
| `/api/media/*` (POST/PATCH/DELETE) | `Handler.media_mutate` `app.py:532`. GET đi qua `media_get` `:497` | `upload_media` |
| `/api/skills/<action>` | `Handler.skill_action` `app.py:1025` → `SkillCenter.handle` | `NEEDS[action]` theo vai trò `role_for(...)`. `ENGINE_ACTIONS` cần thêm `run_workflow` (`runner/skillcenter/center.py:18-43`) |
| `/api/workflows/*` | `Handler.workflow_action` `app.py:1038` | `can_workflow(slug)` |
| `/api/narration/*` | `Handler.narration_action` `app.py:1118` | feature `narration` |
| `/api/voice/*` | `Handler.voice_action` `app.py:1189` | feature `ai_voice` |
| `/api/claude/*` | `Handler.claude_bridge` `app.py:1290` | — |
| `/api/short/*` | `Handler.short_action` `app.py:969` | **Đã bỏ**: trả 404 (`app.py:973`) |

## 4. Danh mục route (sinh tự động)

Cột "Xử lý ở backend" cho biết dòng và hàm chứa trong `app.py`. Hàm `do_GET` / `media_get` tương ứng với GET. Hàm `do_POST` và các hàm `*_action` tương ứng với POST. Dòng nằm trong `JOB_PATHS`/`MEDIA_PATHS` là nơi khai báo cổng quyền. "—" nghĩa là không thấy literal trong `web/*.js`: route có thể được gọi qua prefix động, hoặc thuộc tính năng đã bỏ.

Ghi chú: `/api/chatgpt-api/settings` được gọi từ `web/app.js:2271` nhưng **không có ở backend**, nên trả 404 (`app.py:2169`). Xem mục Phát hiện trong `GUI_MIGRATION_INVENTORY.md`.

| Route | Kiểu | Xử lý ở backend (file:dòng · hàm) | Gọi từ web/ (file:dòng) |
|---|---|---|---|
| `/api/accounts` | exact | `app.py:1667` · Handler.do_POST | `web/app.js:198`<br>`web/app.js:198` |
| `/api/accounts/check` | exact | `app.py:585` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1679` · Handler.do_POST | `web/app.js:206` |
| `/api/accounts/check-all` | exact | `app.py:585` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1683` · Handler.do_POST | `web/app.js:200` |
| `/api/accounts/delete` | exact | `app.py:1673` · Handler.do_POST | `web/app.js:206` |
| `/api/accounts/login-all` | exact | `app.py:584` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1671` · Handler.do_POST | `web/app.js:199` |
| `/api/accounts/unblock` | exact | `app.py:1677` · Handler.do_POST | `web/app.js:203` |
| `/api/accounts/update` | exact | `app.py:1687` · Handler.do_POST | `web/app.js:205`<br>`web/app.js:206` |
| `/api/batch/stitch` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1717` · Handler.do_POST | `web/app.js:1953` |
| `/api/characters/add` | exact | `app.py:2084` · Handler.do_POST | `web/app.js:1465` |
| `/api/characters/apply` | exact | `app.py:2070` · Handler.do_POST | `web/app.js:1428` |
| `/api/characters/approve` | exact | `app.py:2097` · Handler.do_POST | `web/app.js:1496` |
| `/api/characters/asset` | exact | `app.py:2090` · Handler.do_POST | `web/app.js:1480` |
| `/api/characters/delete` | exact | `app.py:2101` · Handler.do_POST | `web/app.js:1500` |
| `/api/characters/extract` | exact | `app.py:2059` · Handler.do_POST | `web/app.js:1452` |
| `/api/characters/guard` | exact | `app.py:1761` · Handler.do_POST | `web/app.js:1857` |
| `/api/characters/import-folder` | exact | `app.py:1737` · Handler.do_POST | `web/app.js:1853` |
| `/api/characters/lock` | exact | `app.py:2099` · Handler.do_POST | `web/app.js:1499` |
| `/api/characters/master` | exact | `app.py:1729` · Handler.do_POST | `web/app.js:1803` |
| `/api/characters/update` | exact | `app.py:2088` · Handler.do_POST | `web/app.js:1498` |
| `/api/claude/` | prefix | `app.py:2011` · Handler.do_POST | — |
| `/api/claude/board` | exact | `app.py:1340` · Handler.claude_bridge | `web/app.js:998` |
| `/api/claude/characters` | exact | `app.py:1458` · Handler.claude_bridge | `web/app.js:883` |
| `/api/claude/folder` | exact | `app.py:1369` · Handler.claude_bridge | `web/app.js:905`<br>`web/app.js:906`<br>`web/app.js:907` |
| `/api/claude/install` | exact | `app.py:1437` · Handler.claude_bridge | `web/app.js:2377` |
| `/api/claude/login` | exact | `app.py:1441` · Handler.claude_bridge | `web/app.js:2378` |
| `/api/claude/machine` | exact | `app.py:1434` · Handler.claude_bridge | `web/app.js:2368` |
| `/api/claude/mark` | exact | `app.py:1483` · Handler.claude_bridge | `web/app.js:889` |
| `/api/claude/notice-seen` | exact | `app.py:1419` · Handler.claude_bridge | `web/app.js:2493` |
| `/api/claude/open-chat` | exact | `app.py:1424` · Handler.claude_bridge | `web/app.js:2491` |
| `/api/claude/read` | exact | `app.py:1448` · Handler.claude_bridge | `web/app.js:879` |
| `/api/claude/send` | exact | `app.py:1395` · Handler.claude_bridge<br>`app.py:1410` · Handler.claude_bridge | `web/app.js:903` |
| `/api/claude/settings` | exact | `app.py:1353` · Handler.claude_bridge | `web/app.js:908`<br>`web/app.js:909`<br>`web/app.js:910`<br>(+4) |
| `/api/claude/status` | exact | `app.py:1338` · Handler.claude_bridge | `web/app.js:890`<br>`web/app.js:892`<br>`web/app.js:897` |
| `/api/claude/unqueue` | exact | `app.py:1445` · Handler.claude_bridge | `web/app.js:2366` |
| `/api/content/` | prefix | `app.py:597` · Handler.required_permission | — |
| `/api/content/camera-custom` | exact | `app.py:1945` · Handler.do_POST | `web/app.js:657` |
| `/api/content/chatgpt-settings` | exact | `app.py:2024` · Handler.do_POST | `web/app.js:634`<br>`web/app.js:645`<br>`web/app.js:1451` |
| `/api/content/english-run` | exact | `app.py:2026` · Handler.do_POST | `web/app.js:647` |
| `/api/content/export-xlsx` | exact | `app.py:1895` · Handler.do_POST | `web/app.js:301` |
| `/api/content/plugin` | exact | `app.py:1948` · Handler.do_POST | `web/app.js:620` |
| `/api/content/review-prompts` | exact | `app.py:1923` · Handler.do_POST | `web/app.js:675` |
| `/api/content/review-rules` | exact | `app.py:2021` · Handler.do_POST | `web/app.js:658`<br>`web/app.js:660` |
| `/api/content/web-login` | exact | `app.py:2105` · Handler.do_POST<br>`app.py:2107` · Handler.do_POST | `web/app.js:508`<br>`web/app.js:635` |
| `/api/content/web-run` | exact | `app.py:1903` · Handler.do_POST | `web/app.js:472` |
| `/api/content/web-settings` | exact | `app.py:598` · Handler.required_permission<br>`app.py:1889` · Handler.do_POST | `web/app.js:461` |
| `/api/content/web-stop` | exact | `app.py:598` · Handler.required_permission<br>`app.py:2160` · Handler.do_POST | `web/app.js:510`<br>`web/app.js:771`<br>`web/app.js:1458` |
| `/api/content/web-take` | exact | `app.py:2112` · Handler.do_POST | `web/app.js:509`<br>`web/app.js:770`<br>`web/app.js:1457` |
| `/api/features` | exact | `app.py:2009` · Handler.do_POST | `web/app.js:1122` |
| `/api/flow/create-image` | exact | `app.py:1849` · Handler.do_POST | `web/app.js:1490` |
| `/api/flow/login` | exact | `app.py:1844` · Handler.do_POST | `web/app.js:2437` |
| `/api/folder` | exact | `app.py:1860` · Handler.do_POST | `web/app.js:193` |
| `/api/image-upload` | exact | `app.py:589` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1555` · Handler.do_POST | — |
| `/api/jobs` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1696` · Handler.do_POST | `web/app.js:181`<br>`web/app.js:804`<br>`web/app.js:847`<br>(+2) |
| `/api/jobs/apply-settings` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1765` · Handler.do_POST | `web/app.js:1912` |
| `/api/jobs/attach-characters` | exact | `app.py:584` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1769` · Handler.do_POST | — |
| `/api/jobs/characters` | exact | `app.py:584` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1769` · Handler.do_POST<br>`app.py:1771` · Handler.do_POST | — |
| `/api/jobs/delete` | exact | `app.py:1785` · Handler.do_POST | `web/app.js:265` |
| `/api/jobs/fetch` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1857` · Handler.do_POST | `web/app.js:211` |
| `/api/jobs/reprompt` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1713` · Handler.do_POST | `web/app.js:823` |
| `/api/jobs/rerun` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1782` · Handler.do_POST | `web/app.js:210`<br>`web/app.js:1335` |
| `/api/jobs/update` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1721` · Handler.do_POST | `web/app.js:1322` |
| `/api/library` | exact | `app.py:796` · Handler.do_GET | `web/app.js:145` |
| `/api/library/delete` | exact | `app.py:590` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1788` · Handler.do_POST | — |
| `/api/library/image-upload` | exact | `app.py:589` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1555` · Handler.do_POST<br>`app.py:1560` · Handler.do_POST | — |
| `/api/library/import-flow` | exact | `app.py:590` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1790` · Handler.do_POST | `web/app.js:1493` |
| `/api/license` | exact | `app.py:789` · Handler.do_GET | `web/app.js:2096` |
| `/api/license/` | prefix | `app.py:1501` · Handler.do_POST | — |
| `/api/license/accounts` | exact | `app.py:633` · Handler.license_action | `web/app.js:2223` |
| `/api/license/activate` | exact | `app.py:624` · Handler.license_action | `web/app.js:2035`<br>`web/app.js:2254` |
| `/api/license/beacon` | exact | `app.py:652` · Handler.license_action | `web/app.js:2153`<br>`web/app.js:2156` |
| `/api/license/check` | exact | `app.py:654` · Handler.license_action | `web/app.js:2243` |
| `/api/license/clients` | exact | `app.py:650` · Handler.license_action | `web/app.js:2142` |
| `/api/license/deactivate` | exact | `app.py:626` · Handler.license_action | `web/app.js:2255` |
| `/api/license/delete` | exact | `app.py:642` · Handler.license_action | `web/app.js:2238` |
| `/api/license/init-signing` | exact | `app.py:629` · Handler.license_action | `web/app.js:2257` |
| `/api/license/lock` | exact | `app.py:639` · Handler.license_action | `web/app.js:2235` |
| `/api/license/publish` | exact | `app.py:648` · Handler.license_action | `web/app.js:2240` |
| `/api/license/publisher` | exact | `app.py:646` · Handler.license_action | `web/app.js:2241`<br>`web/app.js:2242` |
| `/api/license/renew` | exact | `app.py:636` · Handler.license_action | `web/app.js:2231` |
| `/api/login` | exact | `app.py:584` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1690` · Handler.do_POST | `web/app.js:206` |
| `/api/logs` | exact | `app.py:785` · Handler.do_GET | `web/app.js:2058` |
| `/api/logs/open-folder` | exact | `app.py:1803` · Handler.do_POST | `web/app.js:2061` |
| `/api/media` | exact | `app.py:500` · Handler.media_get<br>`app.py:798` · Handler.do_GET | `web/app.js:1642` |
| `/api/media/` | prefix | `app.py:1516` · Handler.do_POST | `web/app.js:85`<br>`web/app.js:1589` |
| `/api/media/delete-batch` | exact | `app.py:565` · Handler.media_mutate<br>`app.py:589` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền | `web/app.js:1677`<br>`web/app.js:1684` |
| `/api/media/item/` | prefix | `app.py:593` · Handler.required_permission | `web/app.js:1665`<br>`web/app.js:1665`<br>`web/app.js:1668`<br>(+8) |
| `/api/media/open-folder` | exact | `app.py:567` · Handler.media_mutate | `web/app.js:1710` |
| `/api/media/upload` | exact | `app.py:536` · Handler.media_mutate<br>`app.py:589` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền | `web/app.js:1600` |
| `/api/narration/` | prefix | `app.py:2019` · Handler.do_POST | — |
| `/api/narration/auto` | exact | `app.py:1139` · Handler.narration_action | `web/app.js:2454`<br>`web/app.js:2455` |
| `/api/narration/brief` | exact | `app.py:1153` · Handler.narration_action | `web/app.js:1102` |
| `/api/narration/genre` | exact | `app.py:1161` · Handler.narration_action | `web/app.js:1105` |
| `/api/narration/mux` | exact | `app.py:1172` · Handler.narration_action<br>`app.py:1178` · Handler.narration_action | `web/app.js:1111` |
| `/api/narration/open-genre` | exact | `app.py:1167` · Handler.narration_action | `web/app.js:1103` |
| `/api/narration/reveal` | exact | `app.py:1172` · Handler.narration_action<br>`app.py:1182` · Handler.narration_action | `web/app.js:1112` |
| `/api/narration/sample` | exact | `app.py:1164` · Handler.narration_action | `web/app.js:1104` |
| `/api/narration/status` | exact | `app.py:1137` · Handler.narration_action | `web/app.js:1081` |
| `/api/narration/to-voice` | exact | `app.py:1172` · Handler.narration_action<br>`app.py:1175` · Handler.narration_action | `web/app.js:1109` |
| `/api/open-folder` | exact | `app.py:2162` · Handler.do_POST | `web/app.js:194` |
| `/api/open-link` | exact | `app.py:1795` · Handler.do_POST | `web/app.js:1990` |
| `/api/pause` | exact | `app.py:1853` · Handler.do_POST | `web/app.js:192` |
| `/api/production` | exact | `app.py:800` · Handler.do_GET | `web/production.js:16` |
| `/api/production/agent/api-save` | exact | `app.py:1572` · Handler.do_POST | `web/production-agents.js:95` |
| `/api/production/agent/api-test` | exact | `app.py:586` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1579` · Handler.do_POST | `web/production-agents.js:95` |
| `/api/production/agent/approve` | exact | `app.py:586` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1598` · Handler.do_POST | — |
| `/api/production/agent/approve-batch` | exact | `app.py:587` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1603` · Handler.do_POST | — |
| `/api/production/agent/auto` | exact | `app.py:587` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1605` · Handler.do_POST | `web/production-agents.js:102` |
| `/api/production/agent/configure` | exact | `app.py:1594` · Handler.do_POST | `web/production-agents.js:98` |
| `/api/production/agent/gateway-info` | exact | `app.py:1575` · Handler.do_POST | `web/production-agents.js:93` |
| `/api/production/agent/gateway-save` | exact | `app.py:1577` · Handler.do_POST | `web/production-agents.js:92`<br>`web/production-agents.js:94` |
| `/api/production/agent/login` | exact | `app.py:1586` · Handler.do_POST | — |
| `/api/production/agent/reject` | exact | `app.py:1636` · Handler.do_POST | — |
| `/api/production/agent/rework` | exact | `app.py:1601` · Handler.do_POST | — |
| `/api/production/agent/run` | exact | `app.py:586` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1596` · Handler.do_POST | — |
| `/api/production/agent/stop` | exact | `app.py:1638` · Handler.do_POST | — |
| `/api/production/agent/sync-all` | exact | `app.py:1607` · Handler.do_POST | — |
| `/api/production/agent/sync-muse` | exact | `app.py:1640` · Handler.do_POST | — |
| `/api/production/control` | exact | `app.py:1662` · Handler.do_POST | `web/production.js:75` |
| `/api/production/create` | exact | `app.py:1642` · Handler.do_POST<br>`app.py:1646` · Handler.do_POST | `web/production.js:68` |
| `/api/production/download` | exact | `app.py:802` · Handler.do_GET<br>`app.py:1629` · Handler.do_POST | `web/app.js:445`<br>`web/app.js:453`<br>`web/app.js:732`<br>(+3) |
| `/api/production/download-cancel` | exact | `app.py:1631` · Handler.do_POST | — |
| `/api/production/enable` | exact | `app.py:1660` · Handler.do_POST | `web/production.js:69` |
| `/api/production/pick-video` | exact | `app.py:1634` · Handler.do_POST | `web/app.js:454`<br>`web/production.js:57` |
| `/api/production/queue-muse` | exact | `app.py:587` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1609` · Handler.do_POST | `web/production-agents.js:122` |
| `/api/production/sounds/delete` | exact | `app.py:1626` · Handler.do_POST | `web/production-agents.js:124` |
| `/api/production/sounds/update` | exact | `app.py:1623` · Handler.do_POST | `web/production-agents.js:123` |
| `/api/production/sounds/upload` | exact | `app.py:589` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1518` · Handler.do_POST | `web/production-agents.js:103` |
| `/api/production/task` | exact | `app.py:1664` · Handler.do_POST | `web/production.js:76`<br>`web/production.js:78`<br>`web/production.js:84` |
| `/api/projects` | exact | `app.py:812` · Handler.do_GET | `web/app.js:1379`<br>`web/production.js:16` |
| `/api/projects/create` | exact | `app.py:2044` · Handler.do_POST | `web/app.js:1443` |
| `/api/projects/delete` | exact | `app.py:2057` · Handler.do_POST | — |
| `/api/projects/sequential` | exact | `app.py:1757` · Handler.do_POST | `web/app.js:1880` |
| `/api/retry` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1855` · Handler.do_POST | `web/app.js:207` |
| `/api/review` | exact | `app.py:585` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1692` · Handler.do_POST | `web/app.js:1584` |
| `/api/review-close` | exact | `app.py:1694` · Handler.do_POST | `web/app.js:1584` |
| `/api/scenes/characters` | exact | `app.py:2103` · Handler.do_POST | `web/app.js:1505` |
| `/api/settings/community` | exact | `app.py:1793` · Handler.do_POST | `web/app.js:1986` |
| `/api/settings/gpu` | exact | `app.py:1838` · Handler.do_POST | `web/app.js:2078` |
| `/api/settings/muse-proxy` | exact | `app.py:1812` · Handler.do_POST | `web/app.js:1578` |
| `/api/settings/shared-account` | exact | `app.py:1840` · Handler.do_POST | `web/app.js:1577` |
| `/api/settings/support` | exact | `app.py:1800` · Handler.do_POST | — |
| `/api/settings/theme` | exact | `app.py:1808` · Handler.do_POST | `web/app.js:2057` |
| `/api/shared-login` | exact | `app.py:1842` · Handler.do_POST | `web/app.js:1579` |
| `/api/short/` | prefix | `app.py:2007` · Handler.do_POST | — |
| `/api/short/create` | exact | `app.py:980` · Handler.short_action | `web/app.js:2407` |
| `/api/short/csv` | exact | `app.py:983` · Handler.short_action | `web/app.js:2409` |
| `/api/short/delete` | exact | `app.py:1000` · Handler.short_action | `web/app.js:2447` |
| `/api/short/import-clip` | exact | `app.py:1525` · Handler.do_POST | `web/app.js:2450` |
| `/api/short/library` | exact | `app.py:978` · Handler.short_action | `web/app.js:2392` |
| `/api/short/open` | exact | `app.py:1003` · Handler.short_action | `web/app.js:2446` |
| `/api/short/resolve` | exact | `app.py:996` · Handler.short_action | `web/app.js:2445` |
| `/api/short/settings` | exact | `app.py:986` · Handler.short_action | `web/app.js:2441` |
| `/api/short/start` | exact | `app.py:989` · Handler.short_action | `web/app.js:2434` |
| `/api/short/status` | exact | `app.py:976` · Handler.short_action | `web/app.js:2412` |
| `/api/short/stop` | exact | `app.py:991` · Handler.short_action | `web/app.js:2435` |
| `/api/short/unblock` | exact | `app.py:993` · Handler.short_action | `web/app.js:2439` |
| `/api/skills/` | prefix | `app.py:1027` · Handler.skill_action<br>`app.py:2015` · Handler.do_POST | `web/skill-center.js:18` |
| `/api/start` | exact | `app.py:583` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1851` · Handler.do_POST | `web/app.js:185`<br>`web/app.js:191` |
| `/api/state` | exact | `app.py:729` · Handler.do_GET | `web/app.js:40`<br>`web/app.js:149` |
| `/api/support/chat` | exact | `app.py:2114` · Handler.do_POST | `web/app.js:2349` |
| `/api/support/zalo` | exact | `app.py:2117` · Handler.do_POST | `web/app.js:2361` |
| `/api/update` | exact | `app.py:787` · Handler.do_GET | — |
| `/api/update/check` | exact | `app.py:1507` · Handler.do_POST<br>`app.py:1509` · Handler.do_POST | `web/app.js:2094` |
| `/api/update/install` | exact | `app.py:1507` · Handler.do_POST<br>`app.py:1511` · Handler.do_POST | `web/app.js:2087`<br>`web/app.js:2090`<br>`web/app.js:2092` |
| `/api/update/open-page` | exact | `app.py:1503` · Handler.do_POST | — |
| `/api/veo` | exact | `app.py:696` · Handler.do_GET | `web/app.js:352` |
| `/api/veo/delete` | exact | `app.py:2005` · Handler.do_POST | `web/app.js:261`<br>`web/app.js:402` |
| `/api/veo/enqueue` | exact | `app.py:588` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1974` · Handler.do_POST | `web/app.js:157`<br>`web/app.js:386` |
| `/api/veo/login` | exact | `app.py:1994` · Handler.do_POST | `web/app.js:394`<br>`web/app.js:395` |
| `/api/veo/pause` | exact | `app.py:2001` · Handler.do_POST | `web/app.js:192`<br>`web/app.js:397` |
| `/api/veo/retry` | exact | `app.py:588` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:2003` · Handler.do_POST | `web/app.js:207`<br>`web/app.js:401` |
| `/api/veo/settings` | exact | `app.py:1981` · Handler.do_POST | `web/app.js:392`<br>`web/app.js:393` |
| `/api/veo/start` | exact | `app.py:588` · Handler.JOB_PATHS/MEDIA_PATHS` · cổng quyền<br>`app.py:1976` · Handler.do_POST | `web/app.js:157`<br>`web/app.js:191`<br>`web/app.js:396` |
| `/api/video/` | prefix | `app.py:894` · Handler.do_GET | `web/app.js:97` |
| `/api/voice/` | prefix | `app.py:2017` · Handler.do_POST | — |
| `/api/voice/batch` | exact | `app.py:1233` · Handler.voice_action | `web/app.js:1211`<br>`web/app.js:1216` |
| `/api/voice/cancel` | exact | `app.py:1255` · Handler.voice_action | `web/app.js:1226` |
| `/api/voice/config` | exact | `app.py:1219` · Handler.voice_action | `web/app.js:1258` |
| `/api/voice/create` | exact | `app.py:1229` · Handler.voice_action | `web/app.js:1212` |
| `/api/voice/delete` | exact | `app.py:1257` · Handler.voice_action | `web/app.js:1226` |
| `/api/voice/delete-group` | exact | `app.py:1260` · Handler.voice_action | `web/app.js:1231` |
| `/api/voice/delete-old` | exact | `app.py:1262` · Handler.voice_action | `web/app.js:1235` |
| `/api/voice/delete-preset` | exact | `app.py:1246` · Handler.voice_action | `web/app.js:2471` |
| `/api/voice/delete-profile` | exact | `app.py:1226` · Handler.voice_action | `web/app.js:1253` |
| `/api/voice/edit` | exact | `app.py:1248` · Handler.voice_action | `web/app.js:1222` |
| `/api/voice/install` | exact | `app.py:1217` · Handler.voice_action | `web/app.js:1255` |
| `/api/voice/normalize` | exact | `app.py:1250` · Handler.voice_action | `web/app.js:1208` |
| `/api/voice/open` | exact | `app.py:1279` · Handler.voice_action | `web/app.js:1226`<br>`web/app.js:1257` |
| `/api/voice/presets` | exact | `app.py:1242` · Handler.voice_action | `web/app.js:2459` |
| `/api/voice/restart` | exact | `app.py:1223` · Handler.voice_action | `web/app.js:1256` |
| `/api/voice/retry` | exact | `app.py:1253` · Handler.voice_action | `web/app.js:1223`<br>`web/app.js:1226` |
| `/api/voice/save` | exact | `app.py:1265` · Handler.voice_action | `web/app.js:1193` |
| `/api/voice/save-preset` | exact | `app.py:1244` · Handler.voice_action | `web/app.js:2468` |
| `/api/voice/start-group` | exact | `app.py:1238` · Handler.voice_action | `web/app.js:1215` |
| `/api/voice/status` | exact | `app.py:1214` · Handler.voice_action | `web/app.js:1130` |
| `/api/voice/upload` | exact | `app.py:1539` · Handler.do_POST | `web/app.js:1248` |
| `/api/voice/warm` | exact | `app.py:1221` · Handler.voice_action | `web/app.js:1131` |
| `/api/workflows/` | prefix | `app.py:2013` · Handler.do_POST | — |
| `/api/workflows/clear-requests` | exact | `app.py:1046` · Handler.workflow_action<br>`app.py:1095` · Handler.workflow_action | `web/app.js:1071` |
| `/api/workflows/delete` | exact | `app.py:1060` · Handler.workflow_action | `web/app.js:1064` |
| `/api/workflows/import` | exact | `app.py:1063` · Handler.workflow_action | `web/app.js:1065`<br>`web/app.js:1066` |
| `/api/workflows/list` | exact | `app.py:1045` · Handler.workflow_action<br>`app.py:1050` · Handler.workflow_action<br>`app.py:1053` · Handler.workflow_action | `web/app.js:1009` |
| `/api/workflows/open` | exact | `app.py:1047` · Handler.workflow_action<br>`app.py:1108` · Handler.workflow_action | `web/app.js:1068` |
| `/api/workflows/prompt` | exact | `app.py:1046` · Handler.workflow_action<br>`app.py:1104` · Handler.workflow_action | `web/app.js:1076` |
| `/api/workflows/remove-skill` | exact | `app.py:1069` · Handler.workflow_action | `web/app.js:1067` |
| `/api/workflows/report-error` | exact | `app.py:1074` · Handler.workflow_action | `web/app.js:1888` |
| `/api/workflows/request` | exact | `app.py:1046` · Handler.workflow_action<br>`app.py:1072` · Handler.workflow_action | `web/app.js:1070` |
| `/api/workflows/run` | exact | `app.py:1045` · Handler.workflow_action<br>`app.py:1098` · Handler.workflow_action | `web/app.js:1072` |
| `/api/workflows/save` | exact | `app.py:1058` · Handler.workflow_action | `web/app.js:1060`<br>`web/app.js:1063` |
| `/api/workflows/status` | exact | `app.py:1045` · Handler.workflow_action<br>`app.py:1050` · Handler.workflow_action<br>`app.py:1102` · Handler.workflow_action | `web/app.js:1054` |
| `/api/workflows/stop` | exact | `app.py:1045` · Handler.workflow_action<br>`app.py:1100` · Handler.workflow_action | `web/app.js:1075` |
| `/api/workflows/sync` | exact | `app.py:1047` · Handler.workflow_action<br>`app.py:1106` · Handler.workflow_action | `web/app.js:1069` |
| `/api/(gemini&#124;chatgpt)-api/(\w+(?:-\w+)?)` | regex | `app.py:2121` · Handler.do_POST | `web/app.js:40`<br>`web/app.js:149`<br>`web/app.js:81`<br>(+291) |
| `/api/(gemini&#124;chatgpt)-api/(settings&#124;key-page&#124;models&#124;test)` | regex | `app.py:2120` · Handler.do_POST | `web/app.js:40`<br>`web/app.js:149`<br>`web/app.js:81`<br>(+291) |
| `/api/(video&#124;media)/[a-f0-9]{32}` | regex | `app.py:867` · Handler.do_GET | `web/app.js:40`<br>`web/app.js:149`<br>`web/app.js:81`<br>(+291) |
| `/api/batch/([a-zA-Z0-9-]{16,80})/video` | regex | `app.py:775` · Handler.do_GET | `web/app.js:1948`<br>`web/app.js:1948`<br>`web/app.js:1953` |
| `/api/image/([a-f0-9]{32})/(\d{1,2})` | regex | `app.py:856` · Handler.do_GET | `web/app.js:81` |
| `/api/job/([a-f0-9]{32})` | regex | `app.py:766` · Handler.do_GET | `web/app.js:1276` |
| `/api/library/image/([a-f0-9]{32})` | regex | `app.py:845` · Handler.do_GET | `web/app.js:141`<br>`web/app.js:1298`<br>`web/app.js:1361`<br>(+8) |
| `/api/media/item/([a-f0-9]{32})` | regex | `app.py:560` · Handler.media_mutate | `web/app.js:85`<br>`web/app.js:1589`<br>`web/app.js:1665`<br>(+10) |
| `/api/media/item/([a-f0-9]{32})(?:/(thumbnail&#124;file&#124;download))?` | regex | `app.py:509` · Handler.media_get | `web/app.js:85`<br>`web/app.js:1589`<br>`web/app.js:1665`<br>(+10) |
| `/api/production/([a-f0-9]{32})` | regex | `app.py:804` · Handler.do_GET | `web/app.js:445`<br>`web/app.js:453`<br>`web/app.js:732`<br>(+33) |
| `/api/production/run/([a-f0-9]{32})/(film&#124;manifest&#124;plan\.csv&#124;plan\.json&#124;report\.xlsx&#124;` | regex | `app.py:820` · Handler.do_GET | `web/production-agents.js:45`<br>`web/production-agents.js:56`<br>`web/production-agents.js:61`<br>(+6) |
| `/api/production/sound/([a-f0-9]{32})` | regex | `app.py:837` · Handler.do_GET | `web/production-agents.js:42`<br>`web/production.js:22`<br>`web/production.js:81` |
| `/api/project/([a-f0-9]{32})` | regex | `app.py:814` · Handler.do_GET | `web/app.js:1386` |
| `/api/veo/file/([a-f0-9]{32})` | regex | `app.py:703` · Handler.do_GET | `web/app.js:317`<br>`web/app.js:361` |
| `/api/voice/(file&#124;ref&#124;export)/([a-f0-9]{12})` | regex | `app.py:710` · Handler.do_GET | `web/app.js:1130`<br>`web/app.js:1131`<br>`web/app.js:1170`<br>(+27) |
