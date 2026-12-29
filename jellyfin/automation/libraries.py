"""Register the managed libraries after the owner signs into Seerr."""
from connect import api, keys, secret, json, session
settings=json.loads(secret('seerr/settings.json'))
jf=settings['jellyfin']
base='http://127.0.0.1:8096'
public=session.get(base+'/System/Info/Public',timeout=10).json()
if not jf.get('apiKey') or public['Id']!=jf['serverId']:
    raise SystemExit('Sign in to this Jellyfin instance in Seerr first.')
headers={'Authorization':f'MediaBrowser Client="Media setup", Device="localhost", DeviceId="media-setup", Version="1.0", Token="{jf["apiKey"]}"'}
endpoint=base+'/Library/VirtualFolders'
def libraries():
    r=session.get(endpoint,headers=headers,timeout=10)
    r.raise_for_status()
    return r.json()
for label,kind,sub in [('Managed Movies','movies','movies'),('Managed TV','tvshows','tv'),('Managed Music','music','music')]:
    path='/managed/'+sub
    folders=libraries()
    if any(path in item['Locations'] for item in folders):
        continue
    if any(item['Name']==label for item in folders):
        raise SystemExit('Existing library name collision: '+label)
    session.post(endpoint,headers=headers,params=dict(name=label,collectionType=kind,paths=path,refreshLibrary='true'),timeout=60).raise_for_status()
    if not any(path in item['Locations'] for item in libraries()):
        raise SystemExit('Check Jellyfin path for '+label)
    print('Added',label)
keys['seerr']=settings['main']['apiKey']
for lib in api('seerr','settings/jellyfin/library/sync',{}):
    if lib.get('name') in ['Managed Movies','Managed TV','Movies'] and lib['type'] in ['movie','show','tvshows','movies','tv']:
        api('seerr','settings/jellyfin/library/'+str(lib['id']),{'enabled':True},'PUT')
        print('Enabled',lib['name'])
