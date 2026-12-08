import json
f = r'results/runs/run_20261105_192058_374e84.json'
d = json.load(open(f, encoding='utf-8'))
vals = d['values']; t = d['time']
print('channels', len(vals), 'samples', len(t))
for i, ch in enumerate(vals):
    tail = ch[-500:]
    head = ch[:5]
    print(i, 'mean_tail=%.4f' % (sum(tail)/len(tail)), 'min=%.4f' % min(ch), 'max=%.4f' % max(ch), 'first3=', [round(x,3) for x in head])
