"""Run from the app folder. Reads only the staged ten-reel corpus and local models."""
import json, hashlib, sys, time
from pathlib import Path
from shots import ShotIndex, key_for
from vision import Encoder, Ranker
from semantic import SemanticIndex

ROOT = Path('../../work')
STAGE = ROOT/'siglip-benchmark'
PLAN = json.loads(Path('review-set.json').read_text())
OUT = ROOT/'review-v2'
OUT.mkdir(exist_ok=True)


def baseline(rows):
    floor = max([43]+[m['score']-13 for r in rows for m in r['moments'] if m['lane']=='direct'])
    hits, seen = [], []
    for r in sorted(rows, key=lambda r: (-r['score'], r['title'], r['id'])):
        accepted = []
        for m in r['moments']:
            fp = int(m['fingerprint'],16)
            if m['lane']=='direct' and m['score']>=floor and all(bin(fp^x).count('1')>3 for x in seen):
                accepted.append(fp)
                hits.append([r['id'], m['seek'], m['clip_start'], m['clip_end'], m['score']])
        seen.extend(accepted)
    return hits[:PLAN['budget']]


def corpus():
    idx = ShotIndex(ROOT/'index')
    data = {c['id']:(c,w,v) for c,w,v in idx.collection(['archive','loc','nasa','commons','prelinger'])
            if c['id'] in PLAN['reels']}
    paths = {k:STAGE/(key_for(data[k][0])+'.mkv') for k in PLAN['reels']}
    for k,p in paths.items():
        assert hashlib.sha256(p.read_bytes()).hexdigest()==PLAN['reels'][k]
    return data,paths


def run():
    data, paths = corpus()
    index = SemanticIndex(STAGE/'qdrant')
    enc = None
    for i,q in enumerate(PLAN['queries']+PLAN['holdout']):
        if (i>=len(PLAN['queries'])) != ('--holdout' in sys.argv):
            continue
        start = time.monotonic()
        enc = enc or Encoder()
        rank = Ranker(enc,q,'')
        rows = [rank.rank(*x) for x in data.values()]
        current = baseline(rows)
        middle = time.monotonic()
        raw = index.search(q,30)
        assert all(x['media_id'] in paths for x in raw)
        sig = [[x[k] for k in ('media_id','keyframe_timestamp','start_time','end_time','score')] for x in raw[:PLAN['budget']]]
        stop = time.monotonic()
        result = dict(query=q,current=current,sig=sig,seconds=[middle-start,stop-middle],raw=raw)
        (OUT/f'{i}.json').write_text(json.dumps(result))
        print(i,len(current),result['seconds'],flush=True)
    index.close()




def sheets(indices, groups):
    import cv2
    import numpy as np
    _,paths = corpus()
    for i in indices:
        result = json.loads((OUT/f'{i}.json').read_text())
        images = []
        for name in groups:
            for n,(key,t,a,b,score) in enumerate(result[name]):
                cap = cv2.VideoCapture(str(paths[key]))
                cap.set(cv2.CAP_PROP_POS_MSEC,max(0,t-1.5)*1000)
                frames = []
                while True:
                    ok,frame = cap.read()
                    if not ok:
                        break
                    ts = cap.get(cv2.CAP_PROP_POS_MSEC)/1000
                    frames.append((ts,cv2.resize(frame,(112,75))))
                    if ts>t+.72 or len(frames)>200:
                        break
                cap.release()
                row = np.zeros((86,419,3),np.uint8)
                for k,at in enumerate([t-.60,t,t+.60]):
                    if frames:
                        row[:75,k*112:k*112+112] = min(frames,key=lambda f:abs(f[0]-at))[1]
                for j,label in enumerate([name[:3]+str(n+1),str(list(paths).index(key))+' '+str(round(t,3)),str(round(a,2)),str(round(b,2))]):
                    cv2.putText(row,label,(338,15+18*j),0,.39,(255,255,255))
                images.append(row)
        if not images:
            (OUT/f'{groups[0]}{i}.jpg').unlink(missing_ok=True)
        if images:
            while len(images)%2:
                images.append(images[-1]*0)
            cv2.imwrite(str(OUT/f'{groups[0]}{i}.jpg'),np.hstack(np.split(np.vstack(images),2)))


def compare(indices):
    from sequence import Sequence, page
    data,_ = corpus()
    enc = None
    for i in indices:
        path = OUT/f'{i}.json'
        result = json.loads(path.read_text())
        for name,extra in [('verified',[]),('union',result['raw'])]:
            start = time.monotonic()
            enc = enc or Encoder()
            rank = Ranker(enc,result['query'],'')
            verifier = Sequence(rank,enc,ROOT/'index/frames',extra)
            matches = []
            ready = {}
            for x in data.values():
                row = verifier.search(*x,rank.rank(*x))
                if row:
                    matches.append(row)
                    ready[row['id']] = time.monotonic()-start
            result[name+'Ready'] = ready
            result[name+'Time'] = time.monotonic()-start
            result[name] = [[r['id'],m['seek'],m['clip_start'],m['clip_end'],m['score']]
                            for r,m in page(matches)][:PLAN['budget']]
            print(i,name,round(result[name+'Time'],2),[x[1] for x in result[name]],flush=True)
        path.write_text(json.dumps(result))
    sheets(indices,['verified','union'])


def audit(indices):
    """Reuse judgments only when media, anchors and trim bounds match the review."""
    import csv
    with open('review-labels.csv') as source:
        labels = {(int(r['prompt']),r['media_id'],float(r['anchor']),float(r['in']),float(r['out'])):r['label']
                  for r in csv.DictReader(source)}
    for name in ('current','sig','verified','union'):
        total = []
        for i in indices:
            data = json.loads((OUT/f'{i}.json').read_text())
            marks = [labels.get((i,k,round(t,4),round(a,4),round(b,4)),'?') for k,t,a,b,_ in data[name]]
            total.extend(marks)
            print(i,name,''.join(marks) or 'empty')
        print(name,'usable',total.count('Y')+total.count('R'),'distinct',total.count('Y'),
              'returned',len(total),'need review',total.count('?'))


if __name__=='__main__':
    selected = range(len(PLAN['queries']),len(PLAN['queries'])+len(PLAN['holdout'])) if '--holdout' in sys.argv else range(len(PLAN['queries']))
    if '--reuse' not in sys.argv:
        run()
        sheets(selected,['current','sig'])
    compare(selected)
    audit(selected)
