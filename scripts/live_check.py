"""Run a small real-site smoke check without persisting user data."""
from divar_watch.collector import CollectedSource, PoliteCollector
from divar_watch.config import load_settings, load_sources

sources = load_sources()
source = next(s for s in sources if s.key == 'ardakan-electronic-devices')
result = PoliteCollector(load_settings()).collect([source])[source.key]
if not isinstance(result, CollectedSource):
    raise SystemExit(f'Live collection failed: {result}')
if not result.listings:
    raise SystemExit('No listing cards found; site structure or availability needs review.')
print(f'Live collection succeeded: {source.key}, {len(result.listings)} listings')
print('First listing title:', result.listings[0]['title'])
print('First listing URL:', result.listings[0]['url'])
