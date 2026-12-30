"""Bước 04 · Kiểm duyệt: duyệt / sửa / khóa kịch bản, ảnh tham chiếu, so sánh phiên bản, chuyển sang Tạo video hàng loạt.

Chuyển nguyên logic từ tab «Duyệt kịch bản» của AI Skill Center. Chuyển Studio dùng dịch vụ chung services/studio_transfer.
"""
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QLineEdit, QPlainTextEdit,
                               QScrollArea, QToolButton, QVBoxLayout, QWidget)

from ...api import run_async
from ...components.skill_panel import SkillPanel, engine_combo, esc, fmt, line, rich, st, textedit, when
from ...visuals import ImagePicker, SceneArt, load_pixmap
from ...widgets import Pill, button, confirm, field, label, note, row, section, set_icon
from ...services.script_checks import LEVEL_TEXT, run_checks
from ...services.studio_transfer import PrefsResume, apply_target, package_from_read, studio_target, transfer


class ReviewPanel(SkillPanel):
    """Duyệt kịch bản theo cảnh. review `file` là đường dẫn dự án JSON trong output/ (cùng nguồn với Skill Center)."""
    sent_to_studio = Signal(str)     # file vừa chuyển sang Tạo video hàng loạt

    _resume = None
    fixed_project = False            # True: dự án do không gian Viết kịch bản chọn → ẩn ô chọn kết quả riêng
    state = None                     # ProjectState (nếu đặt: có khóa / duyệt từng cảnh, nhớ theo dự án)
    continue_requested = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.drafts = {}             # file -> {chỉ số cảnh: {"base", "prompt", "images"}}: chữ / ảnh đã sửa mà chưa bấm Lưu

    # ---- chỉnh sửa chưa lưu (giữ khi đổi cảnh, đổi bước, bảng tự tải lại) ----
    @staticmethod
    def _base(scene):
        return str(scene.get("prompt") or ""), list(scene.get("images") or [])

    def draft(self, file, index, scene):
        """Bản sửa chưa lưu của một cảnh; None nếu không có hoặc cảnh gốc đã đổi (Agent viết lại, khôi phục…)."""
        d = self.drafts.get(file, {}).get(index)
        if d and d["base"] != self._base(scene):
            self.drafts[file].pop(index)
            return None
        return d

    def set_draft(self, file, index, scene, **changes):
        d = self.draft(file, index, scene) or {"base": self._base(scene), "prompt": self._base(scene)[0], "images": self._base(scene)[1]}
        d.update(changes)
        kept = self.drafts.setdefault(file, {})
        if (d["prompt"], d["images"]) == d["base"]:
            kept.pop(index, None)
        else:
            kept[index] = d

    def _saved(self, file):
        if self.state is not None:
            self.state.edited(file)
        self.data_changed.emit()

    def load_data(self):
        if self.fixed_project and not self.ui["review"]:   # chưa chọn dự án: không tự mở một dự án khác với thanh trên
            return {"list": {"items": []}, "review": None, "missing": True, "empty": True}
        d = {"list": self.c("reviews"), "review": None, "missing": False}
        items = d["list"].get("items") or []
        if not self.ui["review"] and items:
            self.ui["review"] = next((i.get("file") for i in items if i.get("state")), items[0].get("file"))
        if self.ui["review"]:
            try:
                d["review"] = self.c("review", {"file": self.ui["review"]})
            except Exception as e:  # noqa: BLE001 - giống bản web: chưa mở bản duyệt
                if self.fixed_project and "chưa mở bản duyệt" not in str(e):
                    raise            # mất kết nối / tệp hỏng: hiện đúng lỗi
                d["missing"] = True
        return d

    def build(self, d):
        w, lay = self.page()
        data, v, file = d["list"], d["review"], self.ui["review"]
        items = data.get("items") or []
        pick = QComboBox()
        for i in items:
            pick.addItem(f"{i.get('name')} · {st(i.get('state')) if i.get('state') else 'chưa mở duyệt'} · {when(i.get('updated'))}", i.get("file"))
        pick.setCurrentIndex(max(0, pick.findData(file)))
        pick.currentIndexChanged.connect(lambda _i: (self.ui.update(review=pick.currentData(), scene=0), self.render()))
        if d.get("empty"):
            self.set_actions()
            lay.addWidget(note("Chọn hoặc tạo một dự án ở thanh trên để kiểm duyệt.", "accent", "help"))
            lay.addStretch(1)
            return w
        if not items:
            self.set_actions()
            lay.addWidget(note("Chưa có kết quả nào trong output/. Agent viết kịch bản xong sẽ dừng ở đây để duyệt.", "accent", "help"))
            lay.addStretch(1)
            return w
        if not self.fixed_project:
            lay.addWidget(field("Kết quả Agent", pick))
        if d["missing"] or not v:
            self.set_actions()
            lay.addWidget(note("Kết quả này chưa mở bản duyệt. Mở để sửa, tạo phiên bản và duyệt (bản Agent gốc được giữ làm v0).", "warn", "alert"))
            lay.addWidget(row(self.pbtn("Mở bản duyệt", "edit_script", lambda: self.run(
                lambda: self.c("review-open", {"file": file}), "Đã mở bản duyệt (bản Agent gốc được giữ làm v0).",
                lambda _r: (self._saved(file), self.render())), primary=True)))
            lay.addStretch(1)
            return w
        editable = self.can("edit_script")
        scenes = v.get("scenes") or []
        versions = v.get("versions") or []
        cur_v = v.get("version")
        diff_btn = button("So sánh diff", icon="layers", slot=lambda: self._diff_dialog(file, versions))
        diff_btn.setEnabled(bool(cur_v))
        is_approved = v.get("state") == "Approved"
        # Một nút chính: duyệt (nếu chưa) + chuyển sang Tạo video hàng loạt. Duyệt vẫn là bước người bấm (review_required giữ nguyên);
        # chuyển chỉ đưa prompt vào hàng đợi, KHÔNG tự chạy.
        to_queue = button("→ Chuyển sang Tạo video hàng loạt" if is_approved else "Duyệt và chuyển sang Tạo video hàng loạt",
                          primary=True, icon="play", slot=lambda: self._review_to_queue(file, is_approved, scenes))
        to_queue.setEnabled(bool(scenes) and not v.get("blocking") and (is_approved or editable))
        if v.get("blocking"):
            to_queue.setToolTip("Còn cảnh thiếu prompt — bổ sung rồi duyệt.")
        self.set_actions(diff_btn, to_queue)
        lay.addWidget(self._checks_box(file, scenes, v))
        if v.get("state") == "Approved" or v.get("approved") == cur_v:
            lay.addWidget(note(f"<b>Kịch bản đã duyệt (v{v.get('approved')}).</b> Bấm «→ Chuyển sang Tạo video hàng loạt» để đưa prompt sang trang Tạo video hàng loạt (chưa tự chạy).", "ok", "check"))
        else:
            extra = f" · {v['blocking']} cảnh thiếu prompt" if v.get("blocking") else ""
            lay.addWidget(note(f"<b>Kịch bản đang chờ duyệt.</b> Chỉ cần đủ nội dung prompt (và ảnh tham chiếu nếu có) là duyệt và đưa vào hàng đợi được ngay.{esc(extra)}",
                               "warn", "shield"))
        sel = min(int(self.ui.get("scene") or 0), max(0, len(scenes) - 1))
        left, ll = section("Danh sách prompt")
        rows = []
        for s in scenes:
            probs = s.get("problems") or {}
            qc = Pill("Thiếu prompt", "warn") if probs.get("blocking") else Pill("Đạt", "ok")
            qc.setToolTip(" · ".join((probs.get("blocking") or []) + (probs.get("warnings") or [])))
            prompt_text = " ".join(str(s.get("prompt") or "").split())
            snippet = (prompt_text[:90] + "…") if len(prompt_text) > 90 else (prompt_text or "(Chưa có prompt)")
            img_count = len(s.get("images") or [])
            rows.append([f"{int(s.get('scene') or 0):03d}", snippet, f"{img_count} ảnh" if img_count else "—", qc])
        if rows:
            ll.addWidget(self.dtable(["CẢNH", "PROMPT", "ẢNH THAM CHIẾU", "TRẠNG THÁI"], rows,
                                     {0: 68, 2: 120, 3: 108}, stretch=1,
                                     select=lambda r: (self.ui.__setitem__("scene", r), self.render(quiet=True)),
                                     selected=sel, max_rows=12))
        else:
            ll.addWidget(label("Bản duyệt chưa có prompt nào.", "muted"))
        rv, rvl = section("Yêu cầu Agent sửa cả kịch bản")
        rv_note = textedit(height=60, placeholder="vd: Viết gọn lại các prompt, thêm cảnh kết")
        rv_note.setEnabled(editable)
        rv_engine, rv_chat = engine_combo(), QCheckBox("mở cửa sổ chat")
        rvl.addWidget(rv_note)

        def revise():
            text, chat = rv_note.toPlainText().strip(), rv_chat.isChecked()

            keep = sorted(self.state.locked(file)) if self.state is not None else []
            if text and keep:
                text += "\nCác cảnh đã KHÓA, tuyệt đối giữ nguyên: " + ", ".join(map(str, keep)) + "."

            def after(r):
                self.ui["task"] = r.get("id")
                self.task_started.emit(str(r.get("id") or ""))
                if not r.get("chat"):
                    self.watch_task(r.get("id"), file, "Sửa kịch bản")
            self.run(lambda: self.c("review-revise", {"file": file, "note": text, "engine": rv_engine.currentData(), "chat": chat}),
                     lambda r: "Đã mở cửa sổ chat. Agent ghi xong, vào Nhật ký chạy bấm «Áp dụng bản sửa»." if r.get("chat")
                     else "Agent đang sửa kịch bản (chạy nền). Xong tool tự lưu phiên bản mới.", after)
        send = self.pbtn("Gửi yêu cầu sửa", "edit_script", revise, enabled=self.can("run_workflow"))
        set_icon(send, "send", "text")
        rvl.addWidget(row(rv_engine, rv_chat, None, send, stretch_end=False))
        leftcol = QWidget()
        lc = QVBoxLayout(leftcol)
        lc.setContentsMargins(0, 0, 0, 0)
        lc.setSpacing(14)
        for x in (left, rv):
            lc.addWidget(x)
        lc.addStretch(1)

        rightcol = QWidget()
        rc = QVBoxLayout(rightcol)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.setSpacing(14)
        if scenes:
            s = scenes[sel]
            probs = s.get("problems") or {}
            state = "Thiếu prompt" if probs.get("blocking") else "Đạt"
            ed, el = section(f"Cảnh {int(s.get('scene') or 0):03d} · {state}")
            unsaved = self.draft(file, sel, s) or {}
            if unsaved:
                el.addWidget(row(label("Cảnh này có chỉnh sửa chưa lưu.", "small"),
                                 button("Bỏ chỉnh sửa", slot=lambda: (self.drafts.get(file, {}).pop(sel, None), self.render(quiet=True)))))
            prompt_edit = textedit(unsaved.get("prompt", s.get("prompt")), 160, placeholder="Nhập nội dung prompt cho cảnh này…")
            prompt_edit.setReadOnly(not editable)
            prompt_edit.textChanged.connect(lambda: self.set_draft(file, sel, s, prompt=prompt_edit.toPlainText()))
            el.addWidget(field("Prompt", prompt_edit))

            scene_images = list(unsaved.get("images", s.get("images") or []))
            ref_host = QWidget()
            ref_grid = QGridLayout(ref_host)
            ref_grid.setContentsMargins(0, 0, 0, 0)
            ref_grid.setSpacing(8)
            ref_title = label("", "small")

            def refs_changed():
                self.set_draft(file, sel, s, images=list(scene_images))
                render_scene_refs()

            def render_scene_refs():
                while ref_grid.count():
                    item = ref_grid.takeAt(0)
                    if item.widget():
                        item.widget().deleteLater()
                ref_title.setText(f"Ảnh tham chiếu ({len(scene_images)}/10)" if scene_images else "Ảnh tham chiếu (không bắt buộc)")
                if not scene_images:
                    ref_grid.addWidget(label("Chưa gắn ảnh tham chiếu cho cảnh này.", "muted"), 0, 0)
                    return
                cols = 3
                for idx, entry in enumerate(scene_images):
                    tile = QFrame()
                    tile.setObjectName("refTile")
                    tile.setFixedHeight(88)
                    tl = QVBoxLayout(tile)
                    tl.setContentsMargins(0, 0, 0, 0)
                    art = SceneArt(88, radius=8, round_bottom=True)
                    is_token = bool(re.fullmatch(r"[a-f0-9]{32}", str(entry)))
                    short_name = f"Ảnh {idx + 1}" if is_token else str(entry).replace("\\", "/").split("/")[-1][:24]
                    art.set("art", seed=str(entry), caption=short_name)
                    if is_token:
                        load_pixmap(self.api, f"/api/library/image/{entry}", art.set_pixmap)
                    else:
                        try:
                            from pathlib import Path
                            from PySide6.QtGui import QPixmap
                            base_dir = Path(str(file)).resolve().parent
                            cand = (base_dir / str(entry)).resolve()
                            if cand.is_file() and str(cand).startswith(str(base_dir)):
                                pm = QPixmap(str(cand))
                                if not pm.isNull():
                                    art.set_pixmap(pm)
                        except OSError:
                            pass
                    tl.addWidget(art)
                    if editable:
                        rm = QToolButton(art)
                        rm.setObjectName("refRemove")
                        set_icon(rm, "x", "text", size=12)
                        rm.move(6, 6)
                        rm.setToolTip("Bỏ ảnh này")
                        rm.clicked.connect(lambda _=False, ref=entry: (scene_images.remove(ref) if ref in scene_images else None, refs_changed()))
                    ref_grid.addWidget(tile, idx // cols, idx % cols)

            def pick_library_ref():
                if len(scene_images) >= 10:
                    return self.toast("Mỗi cảnh tối đa 10 ảnh tham chiếu.", True)
                dlg = ImagePicker(self, self.api, "Chọn ảnh tham chiếu cho cảnh", exclude=scene_images)

                def chosen(picked):
                    if len(scene_images) + len(picked) > 10:
                        return self.toast("Mỗi cảnh tối đa 10 ảnh tham chiếu.", True)
                    for item in picked:
                        tok = item.get("token")
                        if tok and tok not in scene_images:
                            scene_images.append(tok)
                    refs_changed()
                dlg.picked.connect(chosen)
                dlg.exec()

            def upload_file_ref():
                if len(scene_images) >= 10:
                    return self.toast("Mỗi cảnh tối đa 10 ảnh tham chiếu.", True)
                img_path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh tham chiếu", "", "Ảnh (*.png *.jpg *.jpeg *.webp)")
                if not img_path:
                    return
                try:
                    with open(img_path, "rb") as f:
                        raw_bytes = f.read(10_000_001)
                except OSError as error:
                    return self.toast(str(error), True)
                if len(raw_bytes) > 10_000_000:
                    return self.toast("Ảnh phải có dung lượng tối đa 10 MB.", True)

                def done(image):
                    tok = image.get("token")
                    # tải xong thì bảng có thể đã dựng lại (đổi cảnh…): lấy danh sách mới nhất, không đụng khung đã hủy
                    scene_images[:] = (self.draft(file, sel, s) or {"images": self._base(s)[1]})["images"]
                    if tok and tok not in scene_images and len(scene_images) < 10:
                        scene_images.append(tok)
                    try:
                        refs_changed()
                    except RuntimeError:
                        self.render(quiet=True)
                run_async(lambda: self.api.post("/api/image-upload", raw=raw_bytes,
                                                headers={"Content-Type": "application/octet-stream"}),
                          done, lambda e: self.toast(e, True))

            lib_ref_btn = button("Chọn từ thư viện", icon="image", slot=pick_library_ref)
            up_ref_btn = button("Tải ảnh từ máy", icon="upload", slot=upload_file_ref)
            lib_ref_btn.setEnabled(editable)
            up_ref_btn.setEnabled(editable)
            el.addWidget(row(ref_title, None, lib_ref_btn, up_ref_btn, stretch_end=False))
            el.addWidget(ref_host)
            render_scene_refs()

            more = QWidget()
            ml = QVBoxLayout(more)
            ml.setContentsMargins(0, 0, 0, 0)
            ml.setSpacing(8)
            rw_engine, rw_chat, rw_note = engine_combo(), QCheckBox("cửa sổ chat"), line(placeholder="Ghi chú cho Agent / cho phiên bản")
            ml.addWidget(row(field("Engine viết lại", rw_engine), field("Ghi chú", rw_note), stretch_end=False))
            ml.addWidget(rw_chat)
            ml.addWidget(row(button("↑ Lên", slot=lambda: self._scene_save(file, scenes, sel, None, -1, rw_note.text())),
                             button("↓ Xuống", slot=lambda: self._scene_save(file, scenes, sel, None, 1, rw_note.text())),
                             self.pbtn("Xóa cảnh", "edit_script", lambda: self._scene_save(file, scenes, sel, None, 0, rw_note.text(), drop=True),
                                       danger=True)))
            el.addWidget(self.collapsible("Thứ tự cảnh & viết lại bằng Agent", more))
            el.addWidget(more)
            qc = (probs.get("blocking") or []) + (probs.get("warnings") or [])
            if qc:
                el.addWidget(note("Lưu ý: " + esc(" · ".join(qc)), "warn", "alert"))

            def rewrite():
                n = s.get("scene")
                if self.state is not None and int(n) in self.state.locked(file):
                    return self.toast(f"Cảnh {n} đang khóa nên Agent không viết lại. Bấm «Bỏ duyệt cảnh này» trước.", True)

                def after(r):
                    self.ui["task"] = r.get("id")
                    self.task_started.emit(str(r.get("id") or ""))
                    if not r.get("chat"):
                        self.watch_task(r.get("id"), file, f"Viết lại cảnh {n}")
                self.run(lambda: self.c("review-rewrite", {"file": file, "scene": int(n), "note": rw_note.text(), "engine": rw_engine.currentData(),
                                                           "chat": rw_chat.isChecked()}),
                         lambda r: "Đã mở cửa sổ chat. Agent ghi xong, vào Nhật ký bấm «Áp dụng cảnh viết lại»." if r.get("chat")
                         else f"Agent đang viết lại cảnh {n}. Xong sẽ thành phiên bản mới (cần duyệt lại).", after)
            rw = self.pbtn("Viết lại cảnh", "edit_script", rewrite, enabled=self.can("run_workflow"))
            set_icon(rw, "sparkles", "text")
            sv = self.pbtn("  Lưu chỉnh sửa", "edit_script",
                           lambda: self._scene_save(file, scenes, sel, {"prompt": prompt_edit, "images": list(scene_images)}, 0, rw_note.text()),
                           primary=True)
            set_icon(sv, "check", "accent_text")
            el.addWidget(row(rw, sv))
            rc.addWidget(ed)
        hist, hl = section("Lịch sử bản duyệt")
        for x in reversed(versions):
            n = x.get("v")
            is_cur = n == cur_v
            pill = ("Hiện tại", "accent") if is_cur else (("Khóa", "ok") if n == 0 else ("Đã lưu", "muted"))
            t = self._tile("file", f"v{n} · " + ("Bản gốc" if n == 0 else ("Đang sửa" if is_cur else str(x.get("note") or "Đã lưu")[:40])),
                           ("Không thay đổi" if n == 0 else f"{when(x.get('at'))} · {x.get('by') or ''}"), pill)
            if x.get("summary"):
                t.setToolTip("Agent: " + str(x["summary"])[:400])
            if not is_cur and n is not None:
                self.tile_button(t, lambda n=n: confirm(self, f"Khôi phục bản duyệt về v{n}? (tạo phiên bản mới, cần duyệt lại)") and self.run(
                    lambda: self.c("review-revert", {"file": file, "version": int(n)}), lambda r: f"Đã khôi phục thành phiên bản {r.get('version')}.",
                    lambda _r: (self.drafts.pop(file, None), self._saved(file), self.render())))
            hl.addWidget(t)
        rc.addWidget(hist)
        rc.addStretch(1)
        lay.addWidget(self.hbox((leftcol, 1), (rightcol, 1)))
        lay.addStretch(1)
        return w

    def _checks_box(self, file, scenes, v):
        """Kết quả kiểm tra tự động theo mức: lỗi bắt buộc / cảnh báo / gợi ý / đạt + duyệt từng cảnh (khóa) và duyệt hàng loạt."""
        res = run_checks(scenes)
        box, bl = section("Kiểm tra trước khi duyệt")
        c = res["counts"]
        bl.addWidget(row(Pill(f"{c['error']} lỗi bắt buộc", "danger" if c["error"] else "muted"),
                         Pill(f"{c['warning']} cảnh báo", "warn" if c["warning"] else "muted"),
                         Pill(f"{c['suggestion']} gợi ý", "info" if c["suggestion"] else "muted"),
                         Pill(f"{c['passed']} cảnh đạt", "ok"), stretch_end=False))
        for f in res["findings"][:30]:
            where = f"Cảnh {f['scene']:03d}" if f["scene"] else "Toàn kịch bản"
            bl.addWidget(label(f"[{LEVEL_TEXT[f['level']]}] {where}: {f['message']}",
                               "error" if f["level"] == "error" else "small"))
        if len(res["findings"]) > 30:
            bl.addWidget(label(f"… và {len(res['findings']) - 30} mục khác.", "small"))
        if not res["findings"]:
            bl.addWidget(label("Không phát hiện vấn đề cấu trúc nào.", "muted"))
        if self.state is not None and self.state.project(file):
            locked = self.state.locked(file)
            ok_nums = [int(s.get("scene") or 0) for s in scenes if res["per_scene"].get(int(s.get("scene") or 0), "passed") in ("passed", "suggestion")]
            sel = min(int(self.ui.get("scene") or 0), max(0, len(scenes) - 1))
            cur = int(scenes[sel].get("scene") or 0) if scenes else 0
            can = self.can("edit_script")
            one = self.pbtn("Bỏ duyệt cảnh này" if cur in locked else "Duyệt cảnh đang chọn", "edit_script",
                            lambda: (self.state.lock(cur, cur not in locked, file), self.render(quiet=True)),
                            enabled=can and bool(scenes) and (cur in locked or cur in ok_nums))
            bulk = self.pbtn("Duyệt hàng loạt các cảnh đạt", "edit_script",
                             lambda: (self.state.set("locked", sorted(locked | set(ok_nums)), file), self.render(quiet=True)), enabled=can and bool(ok_nums))
            bl.addWidget(row(one, bulk, label(f"Đã duyệt / khóa {len(locked)}/{len(scenes)} cảnh. Cảnh khóa không bị Agent viết lại.", "small"),
                             stretch_end=False))
        return box

    def _scene_save(self, file, scenes, sel, fields, step, note_text, drop=False):
        """Lưu phiên bản mới: sửa prompt và ảnh tham chiếu của cảnh đang chọn, đổi chỗ (step ±1) hoặc bỏ cảnh (drop)."""
        order = list(range(len(scenes)))
        if drop:
            if not confirm(self, "Xóa cảnh này khỏi bản duyệt? (tạo phiên bản mới)"):
                return
            order.pop(sel)
        elif step:
            j = sel + step
            if not 0 <= j < len(order):
                return
            order[sel], order[j] = order[j], order[sel]
        out = []
        for n, i in enumerate(order):
            orig = {k: val for k, val in scenes[i].items() if k != "problems"}
            sc = dict(orig, _from=i, scene=n + 1)
            unsaved = self.draft(file, i, scenes[i])
            if unsaved:      # mọi cảnh đã sửa mà chưa lưu đều vào phiên bản này (đổi thứ tự / xóa cảnh cũng không mất chữ)
                sc.update(prompt=unsaved["prompt"], images=list(unsaved["images"]))
            if fields is not None and i == sel:
                for k, wdg in fields.items():
                    if k == "images":
                        sc["images"] = list(wdg) if isinstance(wdg, list) else []
                    elif isinstance(wdg, QPlainTextEdit):
                        sc[k] = wdg.toPlainText()
                    elif isinstance(wdg, QLineEdit):
                        sc[k] = wdg.text()
            out.append(sc)
        new_sel = sel if not step else sel + step
        locked = self.state.locked(file) if self.state is not None else set()
        new_locked = sorted(n + 1 for n, i in enumerate(order) if i + 1 in locked)     # khóa đi theo cảnh, không theo số

        def after(_r):
            self.drafts.pop(file, None)
            if self.state is not None and self.state.project(file):
                self.state.set("locked", new_locked, file)
            self.ui["scene"] = max(0, min(new_sel, len(out) - 1))
            self._saved(file)
            self.render(quiet=True)
        self.run(lambda: self.c("review-save", {"file": file, "scenes": out, "note": note_text}),
                 lambda r: f"Đã lưu phiên bản {r.get('version')}. Cần duyệt lại.", after)

    def _review_to_queue(self, file, already_approved=False, scenes=()):
        """Duyệt (nếu chưa duyệt) rồi chuyển thẳng prompt + ảnh tham chiếu sang Tạo video hàng loạt (không tự chạy)."""
        unsaved = [str(s.get("scene") or i + 1) for i, s in enumerate(scenes) if self.draft(file, i, s)]
        if unsaved:   # duyệt lúc này là duyệt bản cũ, chữ vừa sửa không được chuyển đi
            return self.toast(f"Cảnh {', '.join(unsaved[:10])} có chỉnh sửa chưa lưu. Bấm «Lưu chỉnh sửa» rồi duyệt và chuyển.", True)
        studio = (getattr(self.window, "pages", None) or {}).get("studio")
        if studio is None:
            return self.toast("Không tìm thấy trang Tạo video hàng loạt.", True)
        options = dict(studio.video_options())
        cost = float(studio.cost.value() or 1)
        state = self.window.state or {}
        valid_accounts = {a.get("id") for a in (state.get("accounts") or []) if a.get("id")}
        if self._resume is None:
            self._resume = PrefsResume()
        resume = self._resume

        target = studio_target(studio)

        def work():
            if not already_approved:
                self.c("review-approve", {"file": file})
            r = self.api.post("/api/claude/read", {"path": file, "aspect": options.get("aspect") or "16:9",
                                                   "duration": options.get("duration") or 8})
            pkg = apply_target(package_from_read(r, file, options), target)
            res = transfer(self.api, pkg, options=options, cost=cost, valid_accounts=valid_accounts, resume=resume, veo_method=target["veo_method"],
                           mark=lambda: self.api.post("/api/claude/mark", {"signature": r.get("signature"),
                                                                           "folder_key": r.get("folder_key")}))
            res["name"] = r.get("name")
            return res

        def done(res):
            self.render()
            if hasattr(self.window, "refresh"):
                self.window.refresh()
            self.sent_to_studio.emit(file)

        self.run(work, lambda r: f"Đã chuyển {r['count']} prompt của «{r['name']}» sang Tạo video hàng loạt (chưa chạy).", done)

    def _diff_dialog(self, file, versions):
        nums = [x.get("v") for x in versions if x.get("v") is not None]
        if len(nums) < 2:
            self.toast("Chỉ có bản gốc v0 — chưa có gì để so sánh.")
            return
        a, b = (nums[-2], nums[-1])
        dlg = QDialog(self)
        dlg.setWindowTitle("So sánh diff")
        dlg.resize(820, 600)
        lay = QVBoxLayout(dlg)
        ca, cb = QComboBox(), QComboBox()
        for n in nums:
            ca.addItem(f"v{n}", n)
            cb.addItem(f"v{n}", n)
        ca.setCurrentIndex(ca.findData(a))
        cb.setCurrentIndex(cb.findData(b))
        out = rich("")
        out.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(out)
        go = button("So sánh", primary=True, slot=lambda: self._diff(file, ca.currentData(), cb.currentData(), out))
        lay.addWidget(row(field("Từ", ca), field("Đến", cb), go))
        lay.addWidget(area, 1)
        lay.addWidget(row(None, button("Đóng", slot=dlg.accept), stretch_end=False))
        self._diff(file, a, b, out)
        dlg.exec()

    def _diff(self, file, a, b, target):
        def show(r):
            changes = r.get("changes") or []
            parts = [f"<h3>Khác biệt v{esc(r.get('from'))} → v{esc(r.get('to'))} ({len(changes)})</h3>"]
            for c in changes:
                kind = {"added": "thêm", "removed": "bỏ"}.get(c.get("kind"), "đổi")
                parts.append(f"<p><b>Cảnh {esc(c.get('scene'))}</b> · {kind}<br>")
                if c.get("fields"):
                    for k, val in c["fields"].items():
                        parts.append(f"<small>{esc(k)}</small>: <s>{esc(fmt(val.get('before')))}</s> → <u>{esc(fmt(val.get('after')))}</u><br>")
                else:
                    parts.append(f"<small>{esc(fmt(c.get('before') or c.get('after')))}</small>")
                parts.append("</p>")
            if not changes:
                parts.append("<p>Không khác.</p>")
            target.setText("".join(parts))
        self.run(lambda: self.c("review-diff", {"file": file, "from": int(a), "to": int(b)}), None, show)

    def watch_task(self, tid, file, text):
        """Theo dõi một tác vụ Agent chạy nền; xong thì báo + tải lại tab Duyệt kịch bản nếu đang mở đúng kịch bản."""
        def finished(t):
            if t.get("state") == "Completed":
                self.toast(f"{text}: xong → phiên bản mới, cần duyệt lại.")
            elif t.get("state") != "Chat":
                self.toast(f"{text}: không áp dụng được — {t.get('error') or 'xem Nhật ký chạy'}.", True)
            if self.visible_now and self.ui["review"] == file:
                self.render()
            self.data_changed.emit()
        self.poll_task(tid, finished, text)
