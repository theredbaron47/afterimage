"""Opt-in sequence search over the ordered FFmpeg source samples, without reindexing."""
import re
from pathlib import Path

import numpy as np
from PIL import Image

from verification import fingerprint
from vision import archive_alignment, features

CONTRASTS = [
    (r'steam (?:train|locomotive)', 'the front of a steam engine approaching along railway tracks',
     'a street vehicle or the side of a boxcar with no engine visible', .002),
    (r'rocket.*(?:launch|lift|taking off)|liftoff', 'a rocket visibly rising above a launch pad trailing flames and smoke',
     'an onboard view looking down into an engine nozzle or just a bright light in a black sky', -.04),
    (r'speak\w* .*camera|talking head|addressing the camera',
     'a studio interview talking head facing forward addressing the viewer',
     'people performing activities or working inside a vehicle', .045),
    (r'quiet|deserted|little movement|empty street',
     'an empty quiet deserted place', 'a busy crowded scene with people and traffic', .005),
    (r'busy|crowded', 'a busy crowd of people walking', 'a deserted place without people', -.01),
]
PLACES = ('new york|paris|london|chicago|los angeles|san francisco|tokyo|berlin|boston|'
          'rome|moscow|sweden|china|france|england|germany|japan|america|california|florida|'
          'vietnam|hawaii|alaska|central park|brooklyn|manhattan|washington|india|europe')


def context_ok(query, clip):
    record = ' '.join(str(clip.get(field) or '') for field in ('title','description','date')).lower()
    for year,decade in re.findall(r'\b((?:17|18|19|20)\d\d)(s?)\b',query):
        pattern = year[:3]+r'\ds?' if decade else year
        if not re.search(r'\b'+pattern+r'\b',record):
            return False
    for war,pattern in [('world war ii',r'world war ii|wwii|ww2|second world war'),
                        ('world war i',r'world war i|wwi|ww1|first world war')]:
        if re.search(r'\b'+war+r'\b',query) and not re.search(r'\b(?:'+pattern+r')\b',record):
            return False
    places = re.findall(r'\b(?:'+PLACES+r')\b',query.lower())
    places += re.findall(r'\b(?:in|near|from|at) ([A-Z][a-z]+(?: [A-Z][a-z]+)*)',query)
    return all(re.search(r'\b'+re.escape(place.lower())+r'\b',record) for place in places)


class Sequence:
    def __init__(self, rank, encoder, frames, extra=()):
        self.rank = rank
        self.frames = frames
        self.extra = {}
        for hit in extra:
            self.extra.setdefault(hit['media_id'],[]).append(hit['keyframe_timestamp'])
        self.quiet = bool(re.search(r'quiet|little movement|minimal motion|deserted',rank.prompt,re.I))
        self.pairs = [p for p in CONTRASTS if re.search(p[0],rank.prompt,re.I)]
        self.precision = bool(re.search(r'watch repair|mechanical watch|watchmaking|repairing (?:a )?watch',rank.prompt,re.I))
        if self.pairs:
            vec = encoder.text([s for p in self.pairs for s in p[1:3]])
            self.contrasts = vec[::2]-vec[1::2]

    def search(self, clip, windows, vectors, baseline):
        r = self.rank
        frames = [f for w in windows for f in w['frames']]
        bounds = [(w['shot_start'],w['shot_end']) for w in windows for f in w['frames']]
        t = np.array([f['time'] for f in frames])
        sim = (vectors @ r.embeddings.T).reshape(len(t),-1,2).mean(2)
        score = sim[:,0].copy()
        if r.negatives:
            score -= np.maximum(0,sim[:,-len(r.negatives):].max(1)-.10)
        ok = score >= .098
        if r.requirement_embeddings is not None:
            req = vectors @ r.requirement_embeddings.T
            n = len(r.requirements)
            ok &= req[:,:n].min(1) >= np.maximum(.075,req[:,n]-.008)
            if r.naval_action:
                ok &= req[:,1] > req[:,-1]+.01
        if r.check_embeddings is not None:
            checks = vectors @ r.check_embeddings.T
            if r.check:
                other = checks[:,1:3].max(1)
                if r.counter_embeddings is not None:
                    other = np.maximum(other,(vectors @ r.counter_embeddings.T).max(1))
                ok &= checks[:,0] >= other-.012
            if r.title_check:
                ok &= checks[:,-1] < checks[:,3 if r.check else 0]+.025
        if self.pairs:
            margin = (vectors @ self.contrasts.T - [p[3] for p in self.pairs]).min(1)
            ok &= margin >= 0
            score += .15*np.clip(margin,-.05,.05)
        # Split on source cuts, semantic discontinuities and holes in joint evidence.
        runs = []
        for i in np.flatnonzero(ok):
            if (not runs or runs[-1][-1]!=i-1 or bounds[i]!=bounds[i-1]
                    or t[i]-t[i-1]>1.25 or vectors[i] @ vectors[i-1]<.79):
                runs.append([])
            runs[-1].append(i)
        # Flash frames and gate jitter can falsely split a continuous camera view.
        if not runs:
            return None
        view = np.cumsum(np.r_[False, np.einsum("ij,ij->i",vectors[1:],vectors[:-1]) < .94])
        supported = context_ok(r.prompt,clip)
        bonus = np.clip(archive_alignment(clip,r.prompt),-8,5)
        moments = []
        for run in runs:
            if len(run)<2:
                continue
            first,last = run[0],run[-1]
            start,end = bounds[first]
            # Favor interior anchors. Never let an adjacent shot provide confirmation.
            anchor = max(run,key=lambda j: score[j]-.012*(j==first)-.006*(j==last))
            if len(run)==2:
                anchor = last
            a = max(start+.04,t[first],t[anchor]-8)
            b = min(end-.04,t[last]+.35,t[anchor]+12,clip['duration'])
            if b-a < .8:
                continue
            at = round(float(min(b-.15,max(a+.15,t[anchor]))),3)
            nearby = [j for j in run if a-.05<=t[j]<b and abs(t[j]-at)<=1.65]
            if len(nearby)<2:
                continue
            images = []
            for j in nearby:
                with Image.open(self.frames/Path(frames[j]['url']).name) as im:
                    images.append(im.convert('RGB'))
            signal = features(images)
            change = signal['change']
            if change is None or signal['detail']<.045:
                continue
            look = (not self.quiet or change<.028) and (not r.action or change>.003)
            for cue,valid in [('monochrome',signal['chroma']<.13),('color',signal['chroma']>.1),
                              ('dark',signal['light']<.43),('moving',change>.07),('steady',change<.05)]:
                if cue in r.cues:
                    look &= valid
            hit = any(a-.05<=x<b for x in self.extra.get(clip['id'],[]))
            base = any(a-.05<=m['seek']<b and m['lane']=='direct' for m in baseline['moments'])
            strength = .65*score[anchor]+.35*np.mean(score[nearby])
            direct = supported and look and strength >= (.105 if hit or base else .117)
            value = int(np.clip(50+400*(strength-.105)+bonus+3*hit+2*base,1,99))
            # Two frames can be enough for a short insert. For actions with
            # well-known visual confusers demand stronger or longer evidence.
            if r.check and r.action and (value < 60 or (len(nearby)<3 and value<64)
                                         or (self.precision and (len(nearby)<3 or value<70))):
                direct = False
            moments.append(dict(clip_start=round(float(a),3),clip_end=round(float(b),3),seek=at,
                shot_start=start,shot_end=end,key=str(round(at*1000)),score=value,
                frames=[frames[j] for j in nearby],still=frames[anchor]['url'],
                cues=['Ordered source frames']+([] if supported else ['Unconfirmed place or era'])
                     +([] if look else ['Uncertain motion or look']),
                evidence_frames=len(nearby),evidence_window=[float(t[nearby[0]]),float(t[nearby[-1]])],
                lane='direct' if direct else 'supporting',fingerprint=fingerprint(vectors[anchor]),
                view=int(view[anchor]),siglip384=hit,baseline_hit=base,_vector=vectors[anchor]))
        # When there is strong evidence for a particular action, weak alternatives
        # on the same reel need independent corroboration to stay in direct.
        if r.action and moments:
            best = max(m["score"] for m in moments)
            for m in moments:
                if m["score"] < best-15 and not m["baseline_hit"] and not m["siglip384"]:
                    m["lane"] = "supporting"
                    m["cues"].append("Weak action evidence")
        moments.sort(key=lambda m:(m['lane']=='direct',m['score']),reverse=True)
        kept = []
        for m in moments:
            if any((x['view']==m['view'] and abs(x['seek']-m['seek'])<30) or min(x['clip_end'],m['clip_end'])>max(x['clip_start'],m['clip_start']) or
                   (max(x['clip_start'],m['clip_start'])-min(x['clip_end'],m['clip_end'])<1.5
                    and m['_vector'] @ x['_vector']>.94) for x in kept):
                continue
            kept.append(m)
            if len(kept)>=16:
                break
        for m in kept:
            m.pop('_vector')
        if kept:
            return {**clip,'sequence':True,'score':kept[0]['score'],'moments':kept,'sampled':len(t)}


def page(rows):
    # Surface each reel's strongest excerpt before filling with additional cuts.
    candidates = list(unique(rows))
    seen = set()
    def priority(pair):
        row,m = pair
        lead = row['id'] not in seen
        seen.add(row['id'])
        return -(m['score'] + 12*lead)
    return sorted(candidates,key=priority)


def unique(rows):
    seen = []
    for row in sorted(rows,key=lambda c:(-c['score'],c['title'],c['id'])):
        accepted = []
        for m in row['moments']:
            if m['lane']!='direct':
                continue
            fp = int(m['fingerprint'],16)
            if all(bin(fp^prior).count('1')>3 for prior in seen):
                accepted.append(fp)
                yield row,m
        seen.extend(accepted)
