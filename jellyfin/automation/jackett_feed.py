"""Connect the individual Jackett Internet Archive feed to Prowlarr."""
from connect import api, keys, state, ET, json, secret
keys['prowlarr']=ET.parse(state/'prowlarr/config.xml').findtext('ApiKey')
if any('Internet Archive' in i['name'] for i in api('prowlarr','indexer')):
    raise SystemExit('Internet Archive already configured')
source=next(i for i in api('prowlarr','indexer/schema') if i['name']=='Generic Torznab')
source.update(name='Internet Archive (Jackett)',enable=True,appProfileId=api('prowlarr','appprofile')[0]['id'],priority=25,tags=[])
values={'baseUrl':'http://jackett:9117/api/v2.0/indexers/internetarchive/results/torznab',
        'apiKey':json.loads(secret('jackett/Jackett/ServerConfig.json'))['APIKey']}
for field in source['fields']:
    if field['name'] in values:
        field['value']=values[field['name']]
api('prowlarr','indexer',source)
print('Internet Archive connected through Jackett')
