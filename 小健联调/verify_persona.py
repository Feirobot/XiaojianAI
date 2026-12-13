import asyncio, urllib.request as u, json
from websockets.asyncio.client import connect
from datetime import datetime
async def test():
    print(datetime.now().isoformat(timespec='seconds'), 'LAN persona regression')
    headers={'Device-Id':'02:00:00:4a:49:0b','Client-Id':'xiaojian-persona-test','Content-Type':'application/json'}
    req=u.Request('http://192.168.1.2:8003/xiaozhi/ota/', b'{"application":{"version":"1.3.0"}}',headers)
    with u.build_opener(u.ProxyHandler({})).open(req,timeout=5) as response:
        boot=json.load(response)['websocket']
    if not boot['url'].startswith('ws://192.168.1.2:8000/'):
        raise ValueError('Unexpected LAN endpoint')
    headers['Authorization']='Bearer '+boot['token']
    async with connect(boot['url'],additional_headers=headers,open_timeout=7) as ws:
        async def exchange(data):
            await ws.send(json.dumps(data))
            return json.loads(await asyncio.wait_for(ws.recv(),6))
        hello=await exchange(dict(type='hello',version=1,transport='websocket',audio_params=dict(format='opus',sample_rate=16000,channels=1,frame_duration=60)))
        assert hello['type']=='hello'
        print('PASS OTA and hello')
        for role in ['english_teacher','invalid_demo_card','curious_boy','xiaojian']:
            reply=await exchange(dict(type='persona',state='set',preset_id=role))
            print(role,*(reply.get(k) for k in ['status','current_preset_id','applied','code']))
            if role=='invalid_demo_card':
                assert reply.get('code')=='unknown_preset' and reply.get('current_preset_id')=='english_teacher'
            else:
                assert reply.get('status')=='success' and reply.get('applied')=='next_turn' and reply.get('current_preset_id')==role
        print('PASS 4/4 persona acknowledgements. No audio or physical cards tested.')
asyncio.run(test())
