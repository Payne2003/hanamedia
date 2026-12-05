import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from runner.production_agents import AgentReview, ProductionAgents, parse_answer, validate_result
from runner.production_media import inspect_clip, render_timeline, validate_timeline
from runner.store import Store
from runner import video_tools


class Browser:
    name='AI test'
    def __init__(self, answers):
        self.answers=list(answers);self.calls=[];self.job={'id':'','busy':False}
    def start(self, kind, prompt, **kwargs):
        if not self.answers:
            raise ValueError('Không có câu trả lời mô phỏng.')
        self.calls.append((kind,prompt,kwargs))
        answer=self.answers.pop(0)
        self.job={'id':str(len(self.calls)),'busy':False,'result':{'answer':json.dumps(answer)},'error':''}
        return self.job['id']
    def snapshot(self): return dict(self.job)
    def account(self): return {'logged_in':True}
    def cancel(self): self.job['busy']=False


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'studio.sqlite3')
        self.project=self.store.characters.create_project('Wildlife')
        self.scene=self.store.characters.add_scenes(self.project,[{'action':'Dê vượt vách núi'}])[0]
        self.store.production.enable(self.project)
        self.server=SimpleNamespace(store=self.store,license=SimpleNamespace(allows=lambda permission:True),
                                    gemini_web=Browser([]),chatgpt_web=Browser([]))
        self.agents=ProductionAgents(self.server);self.addCleanup(self.agents.close)
        config=self.agents.defaults()
        for agent in config['agents'].values():agent['transport']='browser'
        self.agents.configure(self.project,config)

    def task(self,stage):return next(t for t in self.store.production.snapshot(self.project)['tasks'] if t['stage']==stage)
    def complete_manual(self,stage):
        task=self.task(stage);self.store.production.transition(task['id'],'start')
        self.store.production.transition(task['id'],'complete','Kết quả đã duyệt')
    def prepare_video(self):
        """Hoàn tất thủ công các công đoạn trước video (dự án có sẵn cảnh, không có cảnh khó)."""
        for stage in ('research','script','bible','prompt','pilot'):self.complete_manual(stage)
    def run_agent(self,stage):
        # Máy build Windows ghi SQLite chậm hơn nhiều: chờ đủ lâu, vẫn khẳng định agent đã kết thúc.
        run=self.agents.start(self.task(stage)['id']);self.agents.thread.join(30)
        self.assertFalse(self.agents.thread.is_alive())
        return next(r for r in self.agents.public(self.project)['runs'] if r['id']==run['run_id'])

    def test_research_discussion_is_logged_and_requires_review(self):
        self.server.gemini_web.answers=[{'summary':'Phác thảo từ yêu cầu','needs_review':False}]
        self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        run=self.run_agent('research')
        self.assertEqual(run['status'],'review')
        self.assertEqual(len(run['calls']),2)
        self.assertFalse(self.task('script')['ready'])
        self.agents.apply(run['id'],human=True)
        self.assertTrue(self.task('script')['ready'])
        self.assertEqual(run['result']['reference_video_verified'],False)

    def test_script_creates_scenes_then_bible_and_prompt_link_characters(self):
        self.complete_manual('research')
        with self.store.connect() as db:db.execute('UPDATE production_projects SET target_seconds=20')
        scene=lambda action,hard:dict(purpose='Mở đầu',setting='Núi tuyết',camera='Toàn cảnh',behavior='Quan sát',action=action,duration=10,difficult=hard)
        script=dict(title='Báo tuyết',logline='Một ngày săn mồi',acts=[],scenes=[scene('Dê bước qua khe đá',False),scene('Báo vồ dê',True)],needs_review=False)
        self.server.gemini_web.answers=[script]
        self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        run=self.run_agent('script');self.assertEqual(run['status'],'review')  # điểm duyệt "Sau kịch bản"
        self.agents.apply(run['id'],human=True)
        scenes=self.store.production.snapshot(self.project)['scenes']
        self.assertEqual([s['action'] for s in scenes],['Dê bước qua khe đá','Báo vồ dê'])
        self.assertEqual([s['difficult'] for s in scenes],[0,1])
        bible=dict(subjects=[dict(id='SNOW_LEOPARD_01',species='Báo tuyết',role='thợ săn',appearance='lông xám đốm đen')],
                   environment=dict(biome='núi cao'),continuity_rules=['Báo luôn đi từ trái sang phải'],needs_review=False)
        self.server.gemini_web.answers=[bible];self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        run=self.run_agent('bible');self.agents.apply(run['id'],human=True)
        self.assertEqual(self.store.production.snapshot(self.project)['characters'][0]['code'],'SNOW_LEOPARD_01')
        hard=next(t for t in self.store.production.snapshot(self.project)['tasks'] if t['stage']=='prompt' and t['difficult'])
        self.server.chatgpt_web.answers=[{'prompt':'SCENE 2 — SETTING: Rocky slope at noon; CHARACTERS: One goat, left of frame; CAMERA: Wide shot, static; CHARACTER BEHAVIOR: Calm; ACTION: Snow leopard pounces on a goat; ENDING FRAME: Goat stands on the right rock','subjects':['SNOW_LEOPARD_01'],'needs_review':False}]
        run=self.agents.start(hard['id']);self.agents.thread.join(30)
        board=self.store.production.snapshot(self.project)
        self.assertTrue(board['scenes'][1]['prompt'].startswith('SETTING: Rocky slope'))  # bỏ 'SCENE 2 —', đúng thứ tự trường
        self.assertIn('ACTION: Snow leopard pounces on a goat',board['scenes'][1]['prompt'])
        self.assertTrue(board['scenes'][1]['prompt'].endswith('DURATION: 10 seconds; ASPECT RATIO: 16:9.'))
        sent=self.server.chatgpt_web.calls[-1][1]
        for rule in ('MASTER PROMPT 08','4K UHD','real-time 1x','no slow motion','no music','watermark','ENDING FRAME','POSITION LOCK'):self.assertIn(rule,sent)
        self.assertEqual(board['scenes'][1]['characters'],[board['characters'][0]['id']])
        # Cảnh khó được tạo video trước; cảnh thường chờ duyệt tạo thử.
        video=lambda i:next(t for t in board['tasks'] if t['stage']=='video' and t['scene_id']==board['scenes'][i]['id'])
        self.assertTrue(video(1)['ready']);self.assertFalse(video(0)['ready'])
        self.server.chatgpt_web.answers=[{'prompt':'SETTING: Rocky slope at noon; CHARACTERS: One goat, left of frame; CAMERA: Wide shot, static; CHARACTER BEHAVIOR: Calm; ACTION: Goat walks; ENDING FRAME: Goat stands on the right rock','subjects':['UNKNOWN_01'],'needs_review':False}]
        easy=next(t for t in board['tasks'] if t['stage']=='prompt' and not t['difficult'])
        self.agents.start(easy['id']);self.agents.thread.join(30)
        self.assertIn('mã cá thể',next(r for r in self.agents.public(self.project)['runs'] if r['task_id']==easy['id'])['error'])

    def test_unresolved_disagreement_cannot_self_approve(self):
        self.server.gemini_web.answers=[{'summary':'Draft','needs_review':False},{'summary':'Revised','needs_review':False}]
        self.server.chatgpt_web.answers=[{'approved':False,'issues':['Không đủ bằng chứng'],'needs_review':True}]
        run=self.run_agent('research')
        self.assertEqual(len(run['calls']),3)
        self.assertTrue(run['result']['needs_review'])
        self.assertEqual(run['status'],'review')

    def test_call_budget_and_bad_json_do_not_unlock_downstream(self):
        config=self.agents.settings(self.project);config['max_calls']=1;self.agents.configure(self.project,config)
        self.server.gemini_web.answers=[{'summary':'Draft','needs_review':False}]
        run=self.run_agent('research')
        self.assertIn('giới hạn',run['error']);self.assertEqual(len(run['calls']),1)
        with self.assertRaises(ValueError):self.agents.apply(run['id'],human=True)
        self.agents.reject(run['id']);self.assertEqual(self.task('research')['status'],'error')
        with self.assertRaises(AgentReview):parse_answer('Tôi đã làm xong')
        with self.assertRaises(AgentReview):validate_result('shot_qc',{'passed':'yes','needs_review':False,'observations':[]})

    def test_stale_input_is_not_applied(self):
        self.server.gemini_web.answers=[{'summary':'Draft','needs_review':False}]
        self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        run=self.run_agent('research')
        with self.store.connect() as db:db.execute('UPDATE scenes SET action=? WHERE id=?',('Đã đổi hành động',self.scene))
        with self.assertRaisesRegex(ValueError,'Đầu vào đã đổi'):self.agents.apply(run['id'],human=True)
        self.assertFalse(self.task('script')['ready'])

    def test_restart_does_not_replay_browser_request(self):
        task=self.task('research');self.store.production.transition(task['id'],'start')
        with self.store.connect() as db:
            db.execute("INSERT INTO production_runs(id,project_id,task_id,status,fingerprint,created,updated) VALUES(?,?,?,'running','old',1,1)",('a'*32,self.project,task['id']))
        restarted=ProductionAgents(self.server);self.addCleanup(restarted.close)
        run=restarted.public(self.project)['runs'][0]
        self.assertEqual(run['status'],'review');self.assertIn('giữa tác vụ',run['error'])
        self.assertEqual(self.server.gemini_web.calls,[])

    def test_pause_and_manual_override_cannot_race_agent_review(self):
        self.server.gemini_web.answers=[{'summary':'Draft','needs_review':False}]
        self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        run=self.run_agent('research')
        self.store.production.control(self.project,'pause')
        with self.assertRaises(ValueError):self.agents.apply(run['id'],human=True)
        self.store.production.control(self.project,'resume')
        with self.assertRaisesRegex(ValueError,'agent'):self.store.production.transition(self.task('research')['id'],'complete','Override')

    def test_three_providers_can_review_without_unbounded_conversation(self):
        self.server.claude_web=Browser([{'approved':True,'issues':[],'needs_review':False}])
        config=self.agents.settings(self.project);config['agents']['research']['consultant']='claude'
        self.agents.configure(self.project,config)
        self.server.gemini_web.answers=[{'summary':'Draft','needs_review':False}]
        self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        run=self.run_agent('research')
        self.assertEqual([c['provider'] for c in run['calls']],['gemini','chatgpt','claude'])
        self.assertEqual(run['status'],'review')

    def test_qc_rework_invalidates_downstream_and_disallows_old_take(self):
        self.prepare_video()
        self.store.enqueue(['Goat'],1,'old-take-000000001',scene_ids=[self.scene])
        with self.store.connect() as db:db.execute("UPDATE jobs SET status='done',output='old.mp4'")
        oldjob=self.store.snapshot()['jobs'][0]['id']
        self.agents.sync_muse(self.task('video')['id'])
        self.server.gemini_web.answers=[{'passed':False,'needs_review':True,'observations':[{'time':.2,'description':'Sai nhân vật'}]}]
        self.server.chatgpt_web.answers=[{'approved':True,'issues':[],'needs_review':False}]
        evidence=dict(info={'duration':1,'audio':False},frames=[],decode_ok=True)
        with patch('runner.production_agents.inspect_clip',return_value=evidence):run=self.run_agent('shot_qc')
        self.agents.rework(run['id'],'prompt')
        self.assertTrue(self.task('prompt')['ready'])
        self.assertEqual(self.task('video')['job_id'],None)
        self.assertFalse(self.task('edit')['ready'])
        self.assertEqual(self.agents.public(self.project)['runs'][0]['status'],'superseded')
        self.complete_manual('prompt')
        with self.assertRaises(ValueError):self.agents.sync_muse(self.task('video')['id'],oldjob)
        self.assertTrue(self.store.snapshot()['jobs'])

    def test_real_media_qc_timeline_render_film_approval_and_delivery(self):
        source=Path(self.temp.name)/'source.mp4'
        result=video_tools.run([video_tools.ffmpeg(),'-v','error','-y','-f','lavfi','-i','color=c=green:s=160x90:r=30:d=1.2',
                                '-c:v','libx264','-threads','1',str(source)],30)
        self.assertEqual(result.returncode,0,result.stderr)
        config=self.agents.settings(self.project);config['discussion_rounds']=0;self.agents.configure(self.project,config)
        self.prepare_video()
        self.store.enqueue(['Goat'],1,'real-media-take-00001',scene_ids=[self.scene])
        with self.store.connect() as db:db.execute("UPDATE jobs SET status='done',output=?",(str(source),))
        self.agents.sync_muse(self.task('video')['id'])
        report={'passed':True,'needs_review':False,'observations':[{'time':.3,'description':'Khung hình mẫu đọc được'}]}
        self.server.gemini_web.answers=[report]
        qc=self.run_agent('shot_qc');self.assertEqual(qc['status'],'review')
        self.assertTrue(self.server.gemini_web.calls[-1][2]['lines']['files'])
        self.agents.apply(qc['id'],human=True)
        job=self.task('video')['job_id']
        self.server.gemini_web.answers=[dict(clips=[dict(scene_id=self.scene,job_id=job,**{'in':.1,'out':.9,'speed':1})],needs_review=False)]
        edit=self.run_agent('edit');self.assertTrue(edit['result']['render_pending'])
        self.agents.apply(edit['id'],human=True);self.agents.thread.join(10)
        self.assertFalse(self.agents.thread.is_alive())
        rendered=next(r for r in self.agents.public(self.project)['runs'] if r['id']==edit['id'])
        self.assertFalse(rendered['error']);self.assertTrue(Path(rendered['result']['render']['path']).is_file())
        self.agents.apply(edit['id'],human=True)
        self.server.gemini_web.answers=[report]
        film=self.run_agent('film_qc')
        with self.assertRaisesRegex(ValueError,'âm thanh'):self.agents.apply(film['id'],human=True)
        self.agents.apply(film['id'],human=True,audio_confirmed=True)
        delivery=self.run_agent('delivery')
        # Bản dựng 0,8 giây lệch xa mục tiêu 8–9 phút: kiểm tra bàn giao báo lệch và chờ người dùng duyệt.
        self.assertEqual(delivery['status'],'review')
        self.assertFalse(next(c for c in delivery['result']['checks'] if c['name']=='Thời lượng')['ok'])
        self.agents.apply(delivery['id'],human=True)
        manifest=json.loads(Path(delivery['result']['manifest']).read_text(encoding='utf-8'))
        self.assertEqual(manifest['scenes'][0]['scene_id'],self.scene)
        self.assertEqual(len(manifest['sha256']),64)
        self.assertEqual(self.store.production.snapshot(self.project)['summary']['progress'],100)

    def test_closed_service_cannot_launch_another_browser_job(self):
        self.agents.close()
        with self.assertRaisesRegex(ValueError,'đang đóng'):
            self.agents.start(self.task('research')['id'])
        self.assertEqual(self.server.gemini_web.calls,[])

    def test_api_transport_records_usage_and_does_not_open_browser(self):
        [self.complete_manual(stage) for stage in ('research','script','bible')]
        self.agents.api.vault.save('gemini',key='test-owner-only',max_output_tokens=128)
        script=dict(prompt='SETTING: Rocky slope at noon; CHARACTERS: One goat, left of frame; CAMERA: Wide shot, static; CHARACTER BEHAVIOR: Calm; ACTION: Goat steps over rocks; ENDING FRAME: Goat stands on the right rock',needs_review=False)
        self.agents.api.post=lambda *args:{'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(script)}]}}],
                                          'usageMetadata':{'promptTokenCount':20,'candidatesTokenCount':10}}
        config=self.agents.settings(self.project);config['agents']['prompt'].update(transport='api',provider='gemini',reviewer='',consultant='')
        self.agents.configure(self.project,config)
        run=self.run_agent('prompt')
        self.assertEqual(run['status'],'done');self.assertEqual(run['calls'][0]['transport'],'api')
        self.assertEqual(json.loads(run['calls'][0]['usage'])['input_tokens'],20)
        self.assertEqual(self.server.gemini_web.calls,[])
        self.assertNotIn('test-owner-only',json.dumps(self.agents.public(self.project)))

    def test_gateway_transport_routes_through_real_http_and_keeps_owner_key_off_client(self):
        from runner.ai_api import APIClients
        from runner.ai_gateway import GatewayService,GatewayServer
        self.agents.gateway_enabled=True  # máy chủ trung gian đang tạm ẩn với người dùng; vẫn giữ đường chạy
        owner=APIClients(Path(self.temp.name)/'owner')
        owner.vault.save('gemini',key='test-gateway-owner-only',max_output_tokens=128)
        script=dict(prompt='SETTING: Rocky slope at noon; CHARACTERS: One goat, left of frame; CAMERA: Wide shot, static; CHARACTER BEHAVIOR: Calm; ACTION: Goat steps over rocks; ENDING FRAME: Goat stands on the right rock',needs_review=False)
        owner.post=lambda *args:{'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(script)}]}}],
                                  'usageMetadata':{'promptTokenCount':20,'candidatesTokenCount':10}}
        service=GatewayService(Path(self.temp.name)/'owner',api=owner)
        grant=service.store.create_user('Client test')
        server=GatewayServer(('127.0.0.1',0),service);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            self.agents.api.vault.save_gateway('http://127.0.0.1:'+str(server.server_port),grant['token'])
            [self.complete_manual(stage) for stage in ('research','script','bible')]
            config=self.agents.settings(self.project);config['agents']['prompt'].update(transport='gateway',provider='gemini',reviewer='',consultant='')
            self.agents.configure(self.project,config)
            run=self.run_agent('prompt');self.assertEqual(run['status'],'done')
            self.assertEqual(run['calls'][0]['transport'],'gateway')
            self.assertEqual(service.store.report()[0]['used_tokens'],30)
            self.assertFalse(self.agents.api.vault.public()['gemini']['configured'])
            self.assertNotIn(grant['token'],json.dumps(self.agents.public(self.project)))
        finally:server.shutdown();server.server_close();thread.join()

    def test_defaults_run_on_this_machine_and_old_gateway_config_falls_back_to_browser(self):
        self.assertTrue(all(a['transport']=='browser' for a in self.agents.defaults()['agents'].values()))
        config=self.agents.defaults();config['agents']['script']['transport']='gateway'
        with self.store.connect() as db:
            db.execute('UPDATE production_agent_settings SET config=? WHERE project_id=?',(json.dumps(config),self.project))
        self.assertEqual(self.agents.settings(self.project)['agents']['script']['transport'],'browser')
        with self.assertRaisesRegex(ValueError,'Trình duyệt'):self.agents.configure(self.project,config)
        self.assertNotIn('gateway',{a['transport'] for a in self.agents.public(self.project)['config']['agents'].values()})

    def test_preflight_blocks_before_claiming_task(self):
        self.server.gemini_web.account=lambda:{'logged_in':False}
        with self.assertRaisesRegex(ValueError,'chưa đăng nhập'):self.agents.start(self.task('research')['id'])
        self.assertEqual(self.task('research')['status'],'waiting')
        self.assertEqual(self.server.gemini_web.calls,[])
        readiness=self.agents.public(self.project)['readiness']
        self.assertFalse(readiness['ready']);self.assertTrue(readiness['stages']['research'])
        self.server.gemini_web.account=lambda:{'logged_in':True}
        self.server.chatgpt_web.job['busy']=True
        with self.assertRaisesRegex(ValueError,'đang bận'):self.agents.start(self.task('research')['id'])
        self.server.chatgpt_web.job['busy']=False
        config=self.agents.settings(self.project);config['agents']['research'].update(provider='claude',reviewer='',consultant='')
        self.agents.configure(self.project,config)
        with self.assertRaisesRegex(ValueError,'Claude'):self.agents.start(self.task('research')['id'])
        config['agents']['research'].update(transport='api');self.agents.configure(self.project,config)
        with self.assertRaisesRegex(ValueError,'khóa API'):self.agents.start(self.task('research')['id'])

    def test_edit_call_budget_is_per_scene_so_long_films_can_be_cut(self):
        self.agents.close();self.agents.closing=False;self.agents.stop.clear()
        with self.store.connect() as db:
            run_id='a'*32
            task=self.task('edit')
            db.execute("INSERT INTO production_runs(id,project_id,task_id,status,fingerprint,created,updated) VALUES(?,?,?,'running','x',0,0)",(run_id,self.project,task['id']))
        config=self.agents.settings(self.project);config['max_calls']=1
        self.server.gemini_web.answers=[{'a':1},{'a':2},{'a':3}]
        for scene in ('s1','s2','s3'):
            self.agents.ask(run_id,self.project,'gemini','Đề xuất','p',[],config,scope=scene)
        with self.assertRaisesRegex(AgentReview,'phần này'):
            self.agents.ask(run_id,self.project,'gemini','Đề xuất','p',[],config,scope='s1')

    def test_stop_kills_running_ffmpeg(self):
        from runner import production_media
        stop=threading.Event();timer=threading.Timer(.5,stop.set);timer.start()
        import time
        started=time.monotonic()
        with self.assertRaises(production_media.Stopped):
            production_media.run([video_tools.ffmpeg(),'-v','error','-re','-f','lavfi','-i','color=c=black:s=64x64:r=5:d=60','-f','null','-'],60,stop)
        self.assertLess(time.monotonic()-started,10)

    def test_master_prompt_reverse_engineering_of_the_source_video(self):
        source=Path(self.temp.name)/'source.mp4'
        f=video_tools.ffmpeg()
        result=video_tools.run([f,'-v','error','-y','-f','lavfi','-i','color=c=red:s=320x180:r=25:d=2','-f','lavfi','-i',
                                'color=c=green:s=320x180:r=25:d=3','-f','lavfi','-i','testsrc=s=320x180:r=25:d=2.5','-f','lavfi','-i','sine=d=7.5',
                                '-filter_complex','[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]','-map','[v]','-map','3:a','-c:v','libx264',
                                '-c:a','aac','-shortest',str(source)],60)
        self.assertEqual(result.returncode,0,result.stderr)
        board=self.store.production.create('Nguồn',source_video=str(source),target_seconds=60,clip_seconds=8)
        project=board['project']['id']
        config=self.agents.settings(project);config['agents']['research'].update(reviewer='');self.agents.configure(project,config)
        shot=lambda n:{'cut_check':{'is_real_cut':True,'note':'đổi màu'},'environment':{'terrain':'nền màu'},'characters':[],
                       'character_count':0,'camera':{'shot_size':'toàn cảnh','movement':'cố định','movement_evidence':'5 khung giống nhau'},
                       'action':{'opening':f'mở {n}','middle':[{'time':99,'description':'ngoài shot'}],'ending':f'kết {n}'},
                       'behavior':'không có động vật','ai_difficulty':'Dễ','verification':'Đã xác minh bằng quan sát video','confidence':'Cao'}
        story={'summary':'Ba màn hình thử','who':'Không có động vật','what':'Đổi màu','where':'—','when':'—','why':'—','how':'—',
               'structure':'3 phần','editing':'cắt đều','chapters':[{'name':'Chương 1','start':0,'end':7.5,'shots':['001','002',3]}],
               'emotion_timeline':[],'needs_review':False}
        continuity={'pairs':[{'previous':'001','next':'002','link':'Liên tục do dựng phim tạo ra','issue':'đổi bối cảnh','suggestion':'cắt thẳng'}]}
        self.server.gemini_web.answers=[shot(1),shot(2),shot(3),story,continuity]
        task=next(t for t in board['tasks'] if t['stage']=='research')
        run=self.agents.start(task['id']);self.agents.thread.join(60)
        run=next(r for r in self.agents.public(project)['runs'] if r['id']==run['run_id'])
        self.assertEqual(run['status'],'review',run['error'])
        result=run['result']
        self.assertEqual(result['master_prompt'],'V3.0')
        self.assertEqual([(s['start'],s['end']) for s in result['shots']],[(0.0,2.0),(2.0,5.0),(5.0,7.5)])  # điểm cắt thật
        self.assertEqual(result['counts']['shots'],3);self.assertTrue(result['qc']['ok'])
        self.assertEqual(result['verification']['fps'],25);self.assertTrue(result['verification']['audio'])
        # Ảnh tĩnh: không được ghi "đã xác minh bằng quan sát video"; hành động ngoài mốc shot bị loại.
        self.assertEqual(result['shots'][0]['analysis']['verification'],'Ước lượng từ khung hình')
        self.assertEqual(result['shots'][0]['analysis']['action']['middle'],[])
        self.assertIn('Chưa xác minh',result['shots'][0]['analysis']['sound']['natural'])
        files=[c[2]['lines']['files'] for c in self.server.gemini_web.calls[:3]]
        self.assertEqual([len(x) for x in files],[5,6,6])  # shot sau gửi kèm khung cuối shot trước để kiểm tra điểm cắt
        self.assertEqual(result['story']['chapters'][0]['shots'],['001','002','003'])
        self.assertEqual(result['continuity'][0]['link'],'Liên tục do dựng phim tạo ra')
        self.assertEqual(result['continuity'][1]['link'],'Không đủ bằng chứng xác định')
        from openpyxl import load_workbook
        book=load_workbook(result['excel'])
        self.assertEqual(book.sheetnames,['OVERVIEW','SHOT BY SHOT','STORY STRUCTURE','CONTINUITY MAP','VERIFICATION & QC'])
        self.assertEqual(book['SHOT BY SHOT'].max_row,4);self.assertEqual(book['SHOT BY SHOT'].max_column,28)
        self.assertEqual(book['SHOT BY SHOT'].freeze_panes,'A2');self.assertTrue(book['SHOT BY SHOT'].auto_filter.ref)
        self.assertTrue(result['needs_review'])  # dừng, chờ người dùng yêu cầu bước kịch bản
        # Chạy lại: shot đã phân tích của cùng video không gọi AI lại.
        self.agents.reject(run['id']);self.store.production.transition(task['id'],'retry')
        calls=len(self.server.gemini_web.calls);self.server.gemini_web.answers=[story,continuity]
        self.agents.start(task['id']);self.agents.thread.join(60)
        self.assertEqual(len(self.server.gemini_web.calls),calls+2)

    def test_ai_manager_runs_ready_tasks_until_a_review_gate(self):
        self.store.characters.add_scenes(self.project,[{'action':'Báo rình'}])
        self.store.production.enable(self.project)
        for stage in ('research','script','bible'):self.complete_manual(stage)
        prompt={'prompt':'SETTING: Rocky slope at noon; CHARACTERS: One goat, left of frame; CAMERA: Wide shot, static; CHARACTER BEHAVIOR: Calm; ACTION: Goat walks; ENDING FRAME: Goat stands on the right rock','needs_review':False}
        self.server.chatgpt_web.answers=[prompt,dict(prompt)]
        config=self.agents.settings(self.project);config['agents']['prompt'].update(reviewer='');config['auto_run']=True
        self.agents.configure(self.project,config)
        import time
        deadline=time.monotonic()+60  # máy CI Windows chậm: đợi lâu hơn, xong sớm thì thoát sớm
        prompts=lambda:[t for t in self.store.production.snapshot(self.project)['tasks'] if t['stage']=='prompt']
        while time.monotonic()<deadline and not all(t['status']=='done' for t in prompts()):time.sleep(.05)
        self.assertTrue(all(t['status']=='done' for t in prompts()))
        self.assertEqual(len(self.server.chatgpt_web.calls),2)
        # Tạo thử cảnh khó cần người duyệt: AI Manager dừng ở đây.
        self.assertIsNone(self.agents.next_task(self.project))

    def test_queue_muse_and_sync_all_follow_scene_codes(self):
        self.prepare_video()
        enqueued=[]
        def enqueue(prompts,batch,scene_ids,options):
            enqueued.append((batch,options));self.store.enqueue(prompts,1,batch,scene_ids=scene_ids,options=options)
        self.assertEqual(self.agents.queue_muse(self.project,enqueue)['queued'],1)
        self.assertEqual(self.agents.queue_muse(self.project,enqueue)['queued'],0)  # không gửi trùng
        self.assertTrue(enqueued[0][0].startswith('production-'))
        self.assertEqual(enqueued[0][1],{'duration':10,'aspect':'16:9','resolution':'4K','folder':'Wildlife'})
        with self.store.connect() as db:db.execute("UPDATE jobs SET status='done',output='take.mp4'")
        self.assertEqual(self.agents.sync_all(self.project),{'synced':1,'ambiguous':0})
        self.assertEqual(self.task('video')['status'],'done')

    def test_old_projects_move_script_to_whole_film_stage(self):
        with self.store.connect() as db:
            db.execute("DELETE FROM production_tasks WHERE project_id=? AND stage IN ('script','bible','pilot')",(self.project,))
            db.execute("INSERT INTO production_tasks(id,project_id,scene_id,stage,created,updated) VALUES(?,?,?,'script',0,0)",('b'*32,self.project,self.scene))
        board=Store(self.store.path).production.snapshot(self.project)
        scripts=[t for t in board['tasks'] if t['stage']=='script']
        self.assertEqual([t['scene_id'] for t in scripts],[None])
        self.assertTrue(any(t['stage']=='bible' for t in board['tasks']))

    def test_shot_qc_compares_take_with_source_shot_frames(self):
        root=Path(self.temp.name)
        f=video_tools.ffmpeg()
        take=root/'take.mp4'
        self.assertEqual(video_tools.run([f,'-v','error','-y','-f','lavfi','-i','color=c=green:s=160x90:r=25:d=2','-c:v','libx264',str(take)],60).returncode,0)
        research=self.task('research')
        run_id='c'*32
        evidence=self.agents.root/self.project/run_id/'evidence'/'shots'
        evidence.mkdir(parents=True)
        frames=[]
        for label,time in (('dau',2.04),('giua',3.5),('cuoi',4.88)):
            target=evidence/f'shot-002-{label}.jpg'
            self.assertEqual(video_tools.run([f,'-v','error','-y','-f','lavfi','-i','color=c=red:s=64x36','-frames:v','1',str(target)],30).returncode,0)
            frames.append(dict(label=label,time=time,name=f'shots/shot-002-{label}'))
        with self.store.connect() as db:
            db.execute("INSERT INTO production_runs(id,project_id,task_id,status,fingerprint,result,created,updated) VALUES(?,?,?,'done','x',?,0,0)",
                       (run_id,self.project,research['id'],json.dumps(dict(shots=[dict(id='002',frames=frames)]))))
            db.execute("UPDATE scenes SET source_shots=? WHERE id=?",(json.dumps(['002']),self.scene))
        self.prepare_video()
        self.store.enqueue(['Goat'],1,'source-compare-000001',scene_ids=[self.scene])
        with self.store.connect() as db:db.execute("UPDATE jobs SET status='done',output=?",(str(take),))
        self.agents.sync_muse(self.task('video')['id'])
        config=self.agents.settings(self.project);config['agents']['shot_qc'].update(reviewer='');self.agents.configure(self.project,config)
        report={'passed':True,'needs_review':False,'observations':[{'time':.5,'description':'Dê đứng'}],'issues':[],
                'source_match':{'matches':False,'differences':['Gốc chạy trái sang phải, take chạy ngược lại']}}
        self.server.gemini_web.answers=[report]
        run=self.run_agent('shot_qc')
        sent=self.server.gemini_web.calls[-1]
        self.assertEqual(len(sent[2]['lines']['files']),7)  # 3 khung shot gốc + 4 khung video Muse
        self.assertTrue(sent[2]['lines']['files'][0].endswith('shot-002-dau.jpg'))
        self.assertIn('SOURCE video shot',sent[1])
        self.assertFalse(run['result']['passed'])  # không giống shot gốc → không đạt
        self.assertEqual([r['shot'] for r in run['result']['source_references']],['002','002','002'])
        with self.assertRaises(ValueError):self.agents.apply(run['id'],human=True)

    def test_muse_sync_requires_unambiguous_scene_take(self):
        self.prepare_video()
        self.store.enqueue(['Goat'],1,'muse-sync-000000001',scene_ids=[self.scene])
        with self.assertRaises(ValueError):self.agents.sync_muse(self.task('video')['id'])
        with self.store.connect() as db:db.execute("UPDATE jobs SET status='done',output='take.mp4'")
        self.agents.sync_muse(self.task('video')['id'])
        self.assertTrue(self.task('shot_qc')['ready'])


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
    def clip(self,name,color,audio=False):
        path=self.root/name
        args=[video_tools.ffmpeg(),'-v','error','-y','-f','lavfi','-i',f'color=c={color}:s=160x90:r=30:d=1.2']
        if audio:args+=['-f','lavfi','-i','sine=frequency=400:duration=1.2']
        args+=['-c:v','libx264','-threads','1','-pix_fmt','yuv420p']
        if audio:args+=['-c:a','aac','-shortest']
        result=video_tools.run(args+[str(path)],30)
        self.assertEqual(result.returncode,0,result.stderr)
        return path
    def test_sound_layers_are_mixed_into_the_draft(self):
        from runner.production_media import validate_sound
        take=self.clip('take.mp4','green',audio=True)
        sound=self.root/'wind.wav'
        result=video_tools.run([video_tools.ffmpeg(),'-v','error','-y','-f','lavfi','-i','anoisesrc=d=0.5:a=0.1',str(sound)],30)
        self.assertEqual(result.returncode,0,result.stderr)
        info=video_tools.probe(take)
        takes=[dict(scene_id='s'*32,job_id='j'*32,path=str(take),**info)]
        plan=dict(clips=[dict(scene_id='s'*32,job_id='j'*32,**{'in':.1,'out':1.1,'speed':1})])
        spec=validate_sound(dict(source_audio='mute',layers=[dict(sound_id='w',at=.2,length=.6,volume=.8)]),1.0,{'w':sound})
        with self.assertRaises(ValueError):validate_sound(dict(layers=[dict(sound_id='music',at=0)]),1.0,{'w':sound})
        with self.assertRaises(ValueError):validate_sound(dict(layers=[dict(sound_id='w',at=5)]),1.0,{'w':sound})
        out=render_timeline(plan,takes,self.root/'film.mp4',sounds={'s'*32:spec})
        self.assertTrue(out['info']['audio']);self.assertAlmostEqual(out['info']['duration'],1.0,delta=.2)
        self.assertEqual(out['audio_policy'],'natural_layers_unverified')

    def test_continuous_motion_is_not_a_cut(self):
        from runner.reverse_engineer import detect_shots
        path=self.root/'pan.mp4'
        result=video_tools.run([video_tools.ffmpeg(),'-v','error','-y','-f','lavfi','-i','testsrc2=s=320x180:r=25:d=4',
                                '-vf',"crop=200:120:'t*25':'t*10'",'-c:v','libx264',str(path)],60)
        self.assertEqual(result.returncode,0,result.stderr)
        shots=detect_shots(path,4.0,25)
        self.assertEqual(len(shots),1);self.assertEqual((shots[0]['start'],shots[0]['end']),(0.0,4.0))

    def test_real_ffmpeg_decode_frames_and_trimmed_mixed_audio_render(self):
        files=[self.clip('red.mp4','red',True),self.clip('blue.mp4','blue')]
        evidence=inspect_clip(files[0],self.root/'evidence')
        self.assertEqual(len(evidence['frames']),4);self.assertTrue(evidence['decode_ok'])
        takes=[dict(scene_id=str(i),job_id='job'+str(i),path=str(f),**video_tools.probe(f)) for i,f in enumerate(files)]
        plan={'clips':[dict(scene_id=t['scene_id'],job_id=t['job_id'],**{'in':.2,'out':1.,'speed':1.}) for t in takes]}
        result=render_timeline(plan,takes,self.root/'film.mp4')
        self.assertAlmostEqual(result['info']['duration'],1.6,delta=.15)
        self.assertTrue(result['info']['audio']);self.assertTrue(result['requires_audio_review'])
        self.assertTrue(all(f.is_file() for f in files))
    def test_invalid_cuts_paths_and_missing_scenes_are_rejected(self):
        takes=[dict(scene_id='s',job_id='j',path='trusted.mp4',duration=10,width=160,height=90,audio=False)]
        for clip in [dict(scene_id='s',job_id='j',**{'in':0,'out':11}),
                     dict(scene_id='s',job_id='j',**{'in':float('nan'),'out':2}),
                     dict(scene_id='other',job_id='j',**{'in':0,'out':2}),
                     dict(scene_id='s',job_id='wrong',**{'in':0,'out':2})]:
            with self.assertRaises(ValueError):validate_timeline({'clips':[clip]},takes)
        clip=dict(scene_id='s',job_id='j',path='/etc/passwd',**{'in':0,'out':2})
        self.assertEqual(validate_timeline({'clips':[clip]},takes)[0]['path'],'trusted.mp4')

class BrowserWorkerTests(unittest.TestCase):
    def test_generic_production_job_preserves_raw_json_and_attaches_evidence(self):
        from runner.gemini_web import GeminiWebRunner
        import time
        class Session:
            def __init__(self,profile):self.calls=[]
            def alive(self):return True
            def new_chat(self):self.calls.append('new')
            def wait_ready(self,*args):return True
            def choose_model(self,name):return name
            def attach_images(self,files,*args):self.calls.append(('files',files))
            def ask(self,prompt,*args,**kwargs):self.calls.append(('ask',prompt));return '{"needs_review":true}'
            def close(self):pass
        with tempfile.TemporaryDirectory() as folder:
            runner=GeminiWebRunner(Path(folder)/'profile',session_factory=Session)
            try:
                job=runner.start('production','Structured request',model='Pro',lines={'files':['frame.jpg']})
                deadline=time.monotonic()+3
                while runner.snapshot()['busy'] and time.monotonic()<deadline:time.sleep(.01)
                result=runner.snapshot()
                self.assertEqual(result['id'],job);self.assertFalse(result['error'])
                self.assertEqual(result['result']['answer'],'{"needs_review":true}')
                self.assertIn(('files',['frame.jpg']),runner.session.calls)
                self.assertIn(('ask','Structured request'),runner.session.calls)
            finally:runner.close();runner.thread.join(2)

    def test_explicit_unavailable_model_is_not_silently_replaced(self):
        from runner.gemini_web import GeminiWebRunner
        import time
        class Session:
            sent=False
            def __init__(self,profile):pass
            def alive(self):return True
            def new_chat(self):pass
            def wait_ready(self,*args):return True
            def choose_model(self,name):return ''
            def ask(self,*args,**kwargs):self.sent=True;raise AssertionError('Must not send')
            def close(self):pass
        with tempfile.TemporaryDirectory() as folder:
            runner=GeminiWebRunner(Path(folder)/'profile',session_factory=Session)
            try:
                runner.start('production','Request',model='Unavailable')
                deadline=time.monotonic()+3
                while runner.snapshot()['busy'] and time.monotonic()<deadline:time.sleep(.01)
                self.assertIn('Không chọn được model',runner.snapshot()['error'])
                self.assertFalse(runner.session.sent)
            finally:runner.close();runner.thread.join(2)
