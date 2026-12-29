"""Check local services without disclosing private responses."""
from connect import api, keys, kinds, state, ET, session, secret, json
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
for port,path in [(8096,'health'),(5055,'api/v1/settings/public'),(9117,'UI/Dashboard'),(9443,'api/status'),(8080,''),(8081,'')]:
    protocol='https' if port==9443 else 'http'
    response=session.get(f'{protocol}://127.0.0.1:{port}/{path}',timeout=10,verify=False)
    print(port,response.status_code)
    response.raise_for_status()
for app in [*kinds,'prowlarr']:
    keys[app]=ET.parse(state/app/'config.xml').findtext('ApiKey')
    print(app,api(app,'system/status')['version'],api(app,'config/host')['authenticationMethod'])
    if app in kinds:
        print('roots', [r['path'] for r in api(app,'rootfolder')])
        clients = api(app,'downloadclient')
        tests = api(app,'downloadclient/testall',{})
        print('clients', [r['name'] for r in clients])
        if len(tests) < 2 or not all(t['isValid'] for t in tests):
            raise SystemExit(app+' download client test failed')
        if not api(app,'indexer'):
            raise SystemExit(app+' has no indexer')
        print('indexers',len(api(app,'indexer')))
    else:
        print('apps',[r['name'] for r in api(app,'applications')])
        print('indexers',len(api(app,'indexer')))
settings=json.loads(secret('seerr/settings.json'))
if not settings['public']['initialized']:
    print('Seerr awaiting first owner sign-in')
    raise SystemExit(1)
keys['seerr']=settings['main']['apiKey']
for app in ('sonarr','radarr'):
    route='settings/'+app
    servers=api('seerr',route)
    if not servers:
        raise SystemExit('Missing Seerr service '+app)
    for server in servers:
        api('seerr',route+'/test',server)
    print('Seerr',app,'connected')
