"""python phonebox/test_bridge.py — checks the relay's timer rules against the page's."""
import importlib.machinery
import os

b = importlib.machinery.SourceFileLoader('bridge', os.path.join(os.path.dirname(__file__), 'bridge.pyw')).load_module()
M = 60000
t = b.Timer({'cfg': {'work': 25, 'short': 5, 'long': 15, 'every': 2, 'auto': True}})

# a fresh relay adopts the page's timer on the first sync, an old one keeps its own
f = b.Timer()
f.sync({'st': {'mode': 'short', 'running': True, 'endAt': 123, 'remaining': 1, 'count': 1}})
assert f.st['mode'] == 'short' and f.st['endAt'] == 123
f.sync({'st': {'mode': 'work'}})
assert f.st['mode'] == 'short'

t.sync({'task': 'TP', 'day': '2000-01-01', 'focus': 50, 'blocks': 2})
t.command(1, 0)  # start
assert t.st['running'] and t.st['endAt'] == 25 * M
t.tick(25 * M)  # work ends -> logged, short break starts by itself at the exact end
assert t.st['mode'] == 'short' and t.st['running'] and t.st['endAt'] == 30 * M
assert t.log[-1]['type'] == 'work' and t.log[-1]['mins'] == 25 and t.log[-1]['label'] == 'TP'
t.tick(30 * M)
t.command(2, 31 * M)  # finish the second work block early (1 min) -> long break (every 2)
assert t.st['mode'] == 'long' and t.log[-1]['mins'] == 1
t.command(2, 31 * M + 10000)  # a 10 s break is not logged, long break resets the count
assert t.st['mode'] == 'work' and t.st['count'] == 0 and len(t.log) == 3

# PC asleep: a block that ended long ago does not start the next one
t.command(3, 40 * M); t.command(1, 40 * M)
t.tick(200 * M)
assert t.st['mode'] == 'short' and not t.st['running']

# the page picks up blocks after its last one, and the totals add only what it does not have yet
n = len(t.log)
out = t.sync({'after': t.log[0]['seq']})
assert len(out['log']) == n - 1
assert t.phone(0)['blocks'] == 0  # the reported totals are from another day, these entries are from 1970

# pause keeps what is left; changing the work length resets a stopped work block
t.command(4, 0); t.command(1, 0); t.command(1, 5 * M)
assert not t.st['running'] and t.st['remaining'] == 20 * M
t.command(3, 5 * M); t.sync({'cfg': {'work': 50}})
assert t.st['remaining'] == 50 * M
print('ok')
