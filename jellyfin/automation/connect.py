"""Configure new services through their local APIs. Never print API responses or keys."""
import json
import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import requests

os.chdir(Path(__file__).resolve().parent)
state = Path('state')
ports = dict(sonarr=8989,radarr=7878,lidarr=8686,prowlarr=9696,seerr=5055)
kinds = dict(sonarr='tv',radarr='movies',lidarr='music')
keys = {}
session = requests.Session()
session.trust_env = False

def secret(name):
    return (state/name).read_text().strip()

def api(app, path, payload=None, method=None):
    version = 'v3' if app in ('sonarr','radarr') else 'v1'
    url = f'http://127.0.0.1:{ports[app]}/api/{version}/{path}'
    res = session.request(method or ('GET' if payload is None else 'POST'), url,
                          json=payload,headers={'X-Api-Key':keys[app]},timeout=150)
    if not res.ok:
        fields = []
        try:
            for err in res.json():
                if isinstance(err,dict):
                    fields.append(err.get('propertyName',''))
        except ValueError:
            pass
        raise RuntimeError(f'{app} {path} HTTP {res.status_code} fields {fields}')
    return res.json() if res.content.strip() else None

def secure(app):
    keys[app] = ET.parse(state/app/'config.xml').findtext('ApiKey')
    config = api(app,'config/host')
    if config['authenticationMethod'].lower() in ('none','external') and not config.get('username'):
        config.update(authenticationMethod='forms',authenticationRequired='enabled',
                      username='admin',password=secret(app+'-password'),passwordConfirmation=secret(app+'-password'))
        api(app,'config/host/'+str(config['id']),config,'PUT')
    print(app,'authentication',api(app,'config/host')['authenticationMethod'])

def provider(app,kind,impl,name,values,**options):
    if any(p['name']==name for p in api(app,kind)):
        return
    schema = next(s for s in api(app,kind+'/schema') if s['implementation'].lower()==impl.lower())
    for field in schema['fields']:
        if field['name'] in values:
            field['value']=values[field['name']]
    schema.update(name=name,**options)
    api(app,kind,schema)
    print(app,'connected',name)

def configure(app):
    cat = kinds[app]
    root = '/data/media/'+cat
    if not any(r['path']==root for r in api(app,'rootfolder')):
        folder = dict(path=root)
        if app=='lidarr':
            folder.update(name='Managed music',defaultMetadataProfileId=api(app,'metadataprofile')[0]['id'],
                          defaultQualityProfileId=api(app,'qualityprofile')[0]['id'],
                          defaultMonitorOption='all',defaultNewItemMonitorOption='all',defaultTags=[])
        api(app,'rootfolder',folder)
    provider('prowlarr','applications',app,app.capitalize(),
             dict(prowlarrUrl='http://prowlarr:9696',baseUrl=f'http://{app}:{ports[app]}',
                  apiKey=keys[app]),syncLevel='fullSync',tags=[])
    for client, impl in [('qbittorrent','QBittorrent'),('sabnzbd','Sabnzbd')]:
        values = dict(host=client,port=8080,useSsl=False,username='admin',
                      password=secret(client+'-password'),apiKey=secret('sabnzbd-key') if client=='sabnzbd' else '',
                      movieCategory=cat,tvCategory=cat,musicCategory=cat,category=cat)
        provider(app,'downloadclient',impl,client,values,enable=True,priority=1 if client=='qbittorrent' else 2)
    if app=='lidarr' or not json.loads(secret('seerr/settings.json'))['jellyfin'].get('apiKey'):
        return
    route='settings/'+app
    if not any(x['hostname']==app for x in api('seerr',route)):
        choices=api(app,'qualityprofile')
        profile=next((p for p in choices if p['name']=='HD-1080p'),choices[0])
        service=dict(name=app.capitalize(),hostname=app,port=ports[app],apiKey=keys[app],
                     useSsl=False,baseUrl='',activeProfileId=profile['id'],activeProfileName=profile['name'],
                     activeDirectory=root,tags=[],is4k=False,isDefault=True,syncEnabled=True,
                     preventSearch=False,tagRequests=False,overrideRule=[])
        if app=='radarr':
            service.update(minimumAvailability='released')
        else:
            service.update(seriesType='standard',animeSeriesType='anime',enableSeasonFolders=True,
                           monitorNewItems='all',animeTags=[])
        api('seerr',route,service)
        print('Seerr connected',app,profile['name'])

def torrent():
    base='http://127.0.0.1:8080/api/v2/'
    session.headers['Referer']='http://127.0.0.1:8080/'
    res=session.post(base+'auth/login',data=dict(username='admin',password=secret('qbittorrent-password')),timeout=8)
    if res.status_code!=204 and res.text.strip()!='Ok.':
        raise RuntimeError('qBittorrent login failed')
    preferences = dict(max_ratio_enabled=True, max_ratio=0,
                       max_seeding_time_enabled=True, max_seeding_time=0,
                       max_ratio_act=0)
    session.post(base+'app/setPreferences', data={'json': json.dumps(preferences)},
                 timeout=8).raise_for_status()
    cats=session.get(base+'torrents/categories',timeout=8).json()
    for cat in kinds.values():
        if cat not in cats:
            session.post(base+'torrents/createCategory',data=dict(category=cat,savePath='/data/torrents/'+cat),timeout=8).raise_for_status()
    session.post(base+'auth/logout',timeout=8)
    del session.headers['Referer']
    print('qBittorrent categories ready')

if __name__=='__main__':
    for app in [*kinds,'prowlarr']:
        secure(app)
    keys['seerr']=json.loads(secret('seerr/settings.json'))['main']['apiKey']
    torrent()
    for app in kinds:
        configure(app)
    if not json.loads(secret('seerr/settings.json'))['public']['initialized']:
        print('Finish Seerr onboarding, then run connect.py again.')
    print('Prowlarr indexers:',len(api('prowlarr','indexer')))
