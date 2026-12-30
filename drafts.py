"""Turn a video brief into an ordered set of editable archive selections."""
import re

TRANSITION = re.compile(
    r"(?:[\n;]+|\s+(?:and\s+)?(?:then|next|followed by|cut to|end(?:ing)? with|finish(?:ing)? with)\s+"
    r"|(?<=[.!?])\s+)", re.I)
INTRO = re.compile(
    r"^\s*(?:\d+[.)]\s*|[-•]\s*|(?:open(?:ing)?|start(?:ing)?|begin(?:ning)?|cut|close|end|finish)"
    r"\s+(?:on|with|to)\s+)", re.I)
STYLE = re.compile(r"black[ -]and[ -]white|monochrome|grainy|low[ -]light|muted colors|handheld|"
                   r"slow motion|warm colors|high contrast|nostalgic|dreamy|eerie|quiet|documentary", re.I)


def interpret(brief):
    lines = [INTRO.sub("", value).strip(" ,.–") for value in TRANSITION.split(brief)]
    lines = [line for line in lines if line]
    if len(lines) > 6:
        lines = [*lines[:5], ", ".join(lines[5:])]
    style = list(dict.fromkeys(match.group(0).lower() for match in STYLE.finditer(brief)))
    return [(line, ", ".join([line, *(cue for cue in style if cue not in line.lower())])) for line in lines]


def cut_bounds(moment, duration, target):
    left = max(0, moment["shot_start"])
    right = min(duration, moment["shot_end"])
    # Use the detected shot whenever possible. Keep tiny flashes useful in the edit.
    if right - left < .35:
        left, right = moment["clip_start"], min(duration, moment["clip_end"])
    length = min(target, right - left)
    start = max(left, min(moment["seek"] - length * .4, right - length))
    return round(start, 3), round(start + length, 3)


def assemble(choices, beats, duration):
    timeline, missing = [], []
    used = {}
    sources = set()
    for (beat, _), matches in zip(beats, choices):
        options = [(reel, moment) for reel in matches for moment in reel["moments"]]
        options.sort(key=lambda pair: (pair[1].get("lane") == "direct", pair[1]["score"]), reverse=True)
        if not options or options[0][1]["score"] < 36:
            missing.append(beat)
            continue
        remaining = duration / len(beats)
        floor = max(35, options[0][1]["score"] - 13)
        beat_clips = 0
        while remaining >= .5 and beat_clips < 12:
            eligible = []
            for reel, moment in options:
                if moment["score"] < floor or moment.get("lane") == "weak":
                    continue
                start, end = cut_bounds(moment, reel["duration"], min(remaining, 22))
                ranges = used.get(reel["id"], [])
                if end - start < .35 or any(start < prior_end and end > prior_start for prior_start, prior_end in ranges):
                    continue
                rank = moment["score"] + (12 if moment.get("lane") == "direct" else 0) - (5 if ranges else 0) + (2 if reel["source"] not in sources else 0)
                eligible.append((rank, reel, moment, start, end))
            if not eligible:
                break
            _, reel, moment, start, end = max(eligible, key=lambda row: row[0])
            timeline.append(({**reel, "moments": [moment]}, start, end, beat))
            used.setdefault(reel["id"], []).append((start, end))
            sources.add(reel["source"])
            remaining -= end - start
            beat_clips += 1
        if not beat_clips:
            missing.append(beat)
    return timeline, missing
