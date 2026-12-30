"""Encode footage and prompts and rank timestamped matches locally."""
import os
import re
import subprocess
import threading
from pathlib import Path

import numpy as np

from verification import fingerprint, verify

MODEL = "google/siglip2-base-patch16-224"
WIDTH = 384
HEIGHT = 224
STOP = set("""a an and are as at be but by can could feel feeling film footage for from has
i in is it its like look looking looks me of on or scene scenes shot shots show
some that the them this to using want was with would you vibe mood very archival
cinematic vintage old evocative nostalgic moody eerie grainy grain warm cool
quiet lonely melancholic slow fast handheld locked still static changing textured
desaturated monochrome saturated low high contrast darkness dim softly soft muted
uneasy ominous atmospheric dramatic dreamy romantic sparse cluttered candid over
through across toward under around between along into outdoors indoors""".split())
VISUAL_TERMS = {
    "monochrome": r"\b(?:black[ -]and[ -]white|b&w|monochrome|gr[ae]yscale)\b",
    "color": r"\b(?:in color|color footage|saturated colors|vibrant colors|in colour|colorful|colourful)\b",
    "dark": r"\b(?:low[ -]light|dimly lit|dark lighting|underexposed|dark shadows)\b",
    "steady": r"\b(?:still camera|static camera|locked[ -]off|steady shot|minimal motion)\b",
    "moving": r"\b(?:rapid motion|fast movement|energetic movement|lots of movement)\b",
}


def prompt_parts(prompt, avoid):
    split = re.split(r"(?:[,;]\s*|\s+)(?:avoid|without|exclude|no)\s+", prompt, maxsplit=1, flags=re.I)
    positive = split[0].strip(" ,;")
    negatives = re.split(r"[,;\n]+", ";".join([avoid, *split[1:]]))
    clauses = [part.strip(" .") for part in re.split(r"[,;\n]+", positive)]
    clauses = list(dict.fromkeys(part for part in clauses if len(part) > 2))[:5]
    exclusions = [re.sub(r"^(?:avoid|without|exclude|no)\s+", "", part.strip(), flags=re.I)
                  for part in negatives if part.strip()]
    return positive or prompt, clauses if len(clauses) > 1 else [], exclusions[:4]


ALIASES = (
    (r"\b(?:ww2|wwii|world war ii|second world war)\b", "world war ii"),
    (r"\b(?:navel|naval)\b", "naval"),
    (r"\b(?:nyc|new york city)\b", "new york"),
)
ALTERNATIVES = (
    (r"\b(?:naval|battleship|warship)\b", "warship"),
    (r"\b(?:city|street|streetcar)\b", "street scene"),
    (r"\b(?:traffic|commuters|commute)\b", "city traffic"),
    (r"\b(?:ice skating|skaters|iceskaters)\b", "ice skaters"),
    (r"\b(?:rocket|spacecraft|liftoff)\b", "rocket launch"),
    (r"\b(?:home movie|families|family)\b", "home movies"),
    (r"\b(?:factory|assembly line|manufacturing)\b", "industrial factory"),
    (r"\b(?:beach|boardwalk|seaside)\b", "beach seaside"),
)


def subject_words(value):
    clean = re.sub(r"black[ -]and[ -]white|b&w|\bafter dark\b", "", value.lower())
    skip = STOP | {"video", "clip", "clips", "b-roll", "stills", "stock", "real", "visual", "please", "find"}
    return list(dict.fromkeys(word for word in re.findall(r"[\w'-]+", clean)
                              if (len(word) > 2 or word in {"ii", "us", "uk"}) and word not in skip))


def catalog_queries(prompt, terms):
    if terms.strip():
        phrases = (part.strip() for part in re.split(r"[;\n]", terms))
        return list(dict.fromkeys(part for part in phrases if part))[:4]
    positive, clauses, _ = prompt_parts(prompt, "")
    for pattern, replacement in ALIASES:
        positive = re.sub(pattern, replacement, positive, flags=re.I)
    words = subject_words(positive)
    nouns = [word for word in words if not re.fullmatch(r"\d{4}s?", word)]
    if not words:
        return [" ".join(re.findall(r"[\w'-]+", positive)[:5])] if re.search(r"\w", positive) else []
    phrases = [" ".join(words[:6])]
    alternative = next((value for pattern, value in ALTERNATIVES if re.search(pattern, positive, re.I)), "")
    if alternative:
        if "world war ii" in positive.lower() and alternative == "warship":
            alternative = "world war ii warship"
        phrases.append(alternative)
    for clause in clauses:
        group = subject_words(clause)
        if len(group) > 1:
            phrases.append(" ".join(group[:4]))
    phrases.extend([" ".join(nouns[:2]), " ".join(nouns[2:4]), " ".join(nouns[:1])])
    return list(dict.fromkeys(phrase for phrase in phrases if phrase))[:4]


class Encoder:
    def __init__(self):
        import torch
        from huggingface_hub import try_to_load_from_cache
        from transformers import AutoModel, AutoProcessor

        self.torch = torch
        self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        if self.device == "cpu":
            torch.set_num_threads(min(4, os.cpu_count() or 1))
        model_path = MODEL
        cached = try_to_load_from_cache(MODEL, "model.safetensors")
        if isinstance(cached, str):
            model_path = str(Path(cached).parent)
        offline = os.environ.get("AFTERIMAGE_OFFLINE") == "1"
        if offline and model_path == MODEL:
            raise RuntimeError("The vision model is not cached. Start once with internet access to download it.")
        self.processor = AutoProcessor.from_pretrained(model_path, use_fast=False, local_files_only=offline)
        self.model = AutoModel.from_pretrained(model_path, use_safetensors=True,
                                               local_files_only=offline).to(self.device).eval()
        self.lock = threading.Lock()

    def features(self, payload, method):
        with self.lock, self.torch.inference_mode():
            batch = self.processor(return_tensors="pt", **payload).to(self.device)
            values = getattr(self.model, method)(**batch)
            if not self.torch.is_tensor(values):
                values = values.pooler_output
            return self.torch.nn.functional.normalize(values.float(), dim=-1).cpu().numpy()

    def images(self, images):
        return np.concatenate([self.features({"images": images[i:i + 8]}, "get_image_features")
                               for i in range(0, len(images), 8)])

    def text(self, prompts):
        return self.features({"text": prompts, "padding": "max_length",
                              "truncation": True, "max_length": 64}, "get_text_features")


def ffmpeg():
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def command(*args, timeout=22):
    return subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", *args],
                          capture_output=True, timeout=timeout, check=False)


def input_args(address):
    if address.startswith("https://"):
        return ["-rw_timeout", "9000000", "-protocol_whitelist", "https,http,tls,tcp,crypto", "-i", address]
    return ["-i", address]


def probe(address):
    result = command(*input_args(address), timeout=16)
    output = result.stderr.decode(errors="replace")
    duration = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", output)
    video = next((line for line in output.splitlines() if re.search(r"Stream #.*: Video:", line)), "")
    size = re.search(r"(?<![\w])([1-9]\d{1,4})x([1-9]\d{1,4})(?![\w])", video)
    length = sum(float(n) * weight for n, weight in zip(duration.groups(), (3600, 60, 1))) if duration else 0
    return length, (int(size[1]), int(size[2])) if size else (0, 0)


def features(images):
    arrays = np.stack([np.asarray(im.resize((40, 24)), dtype=np.float32) / 255 for im in images])
    luma = arrays @ np.array([.2126, .7152, .0722])
    delta = np.abs(np.diff(luma, axis=0)).mean(axis=(1, 2))
    return dict(light=float(np.median(luma.mean(axis=(1, 2)))),
                chroma=float(np.median(np.quantile(np.ptp(arrays, axis=3), .85, axis=(1, 2)))),
                detail=float(np.max(luma.std(axis=(1, 2)))),
                change=float(np.median(delta)) if delta.size else None)


def sigmoid(value):
    return 1 / (1 + np.exp(-np.clip(value, -30, 30)))


VISUAL_CHECKS = (
    (r"\b(?:naval|navel|warship|battleship|navy)\b",
     "warships, battleships or naval vessels on the water",
     ("ground soldiers in trenches or fields", "airplanes above rural terrain")),
    (r"\b(?:city streets?|street scenes?|streetcar|urban streets?|crowded city)\b",
     "an outdoor city street at street level, sidewalks and urban buildings",
     ("aerial view of rural landscape", "people standing indoors in a room")),
    (r"\b(?:rocket[s]? (?:launch\w*|lift\w* off|taking off|climbing)|liftoff)\b",
     "a rocket lifting off vertically with a visible exhaust plume",
     ("smoke from a factory or building", "machinery inside a factory")),
    (r"\b(?:ice skating|skating on ice|ice skaters)\b",
     "people ice skating on a frozen surface",
     ("people walking or marching in snow in formation", "aerial view of empty terrain with tiny distant figures")),
    (r"\b(?:watch repair|mechanical watch|repairing (?:a )?watch|watchmaking)\b",
     "close-up of a watchmaker using precision tools on the small exposed gears inside a wristwatch or pocket watch",
     ("industrial factory machinery, factory workers handling metal parts", "hands handling ordinary objects or a large clock")),
    (r"\b(?:sprinklers?|sprinkler spray)\b",
     "children running through a visible spray of water from a lawn sprinkler",
     ("children playing outdoors on dry grass without water", "people walking near a house in a garden")),
    (r"\bsteam (?:locomotive|train)\b",
     "a steam locomotive moving on railroad rails with wheels and a smokestack",
     ("a modern electric or diesel train", "guns firing with muzzle smoke, battlefield artillery, or smoke from a ship")),
    (r"\b(?:airplane|aeroplane|aircraft|plane)\b.*\b(?:mountains?|mountainous)\b",
     "a visible airplane in flight against mountains",
     ("aerial view of mountains without an airplane in the frame", "airplane parked on a runway")),
)
GAME = re.compile(r"\b(?:gameplay|video game|esports|e-sports|codleague|call of duty|fortnite|minecraft)\b", re.I)


def archive_alignment(clip, prompt):
    def stem(word):
        return word[:-1] if len(word) > 4 and word.endswith("s") else word

    anchors = {stem(word) for word in subject_words(prompt)[:9] if len(word) > 3}
    title = clip.get("title", "").lower()
    description = clip.get("description", "").lower()
    title_words = {stem(word) for word in re.findall(r"[\w]+", title)}
    all_words = title_words | {stem(word) for word in re.findall(r"[\w]+", description)}
    if not anchors:
        return 0
    # Short subject queries benefit from an exact catalog hit. A descriptive brief
    # relies much more on the visual evidence at the selected timecode.
    simple = len(subject_words(prompt)) <= 5 and not STYLE.search(prompt) and not re.search(
        r"\b(?:quiet|eerie|moody|grainy|lonely|nostalgic|dreamy|desaturated|handheld|cinematic|dramatic)\b",
        prompt, re.I)
    boost = ((18 if simple else 4) * len(anchors & title_words) +
             (6 if simple else 2) * len(anchors & all_words)) / len(anchors)
    if GAME.search(title + " " + description[:400]) and not GAME.search(prompt):
        boost -= 18
    year = clip.get("date", "")[:4]
    if year.isdigit():
        if re.search(r"\bworld war ii\b", prompt, re.I) and 1900 < int(year) < 1937:
            boost -= 9
        if re.search(r"\bworld war i\b(?!i)", prompt, re.I) and 1922 < int(year) < 1939:
            boost -= 8
    return boost


STYLE = re.compile(r"\b(?:black[ -]and[ -]white|b&w|grayscale|blue hour|muted colou?rs?|warm colou?rs?|"
                   r"low[ -]light|close[ -]up|wide shot|high contrast|slow motion|in colou?r|"
                   r"home[ -]movie look|documentary style)\b", re.I)
CONTEXT = re.compile(r"\b(?:world war ii|world war i|\d{4}s?|u\.?s\.?(?=\s)|american)\b", re.I)
NAVAL_ACTION = re.compile(r"\b(?:naval|navy|warships?|battleships?)\b.*\b(?:warfare|combat|battle|gunfire)\b", re.I)


def visual_requirements(positive):
    core = STYLE.sub(" ", CONTEXT.sub(" ", positive))
    clauses = re.split(r"[,;\n]+|\s+(?:and|while)\s+", core)
    requirements = []
    for clause in clauses:
        words = subject_words(clause)
        if words:
            phrase = clause.strip(" .:-")
            requirements.append(" ".join(phrase.split()) if len(words) > 1 else words[0])
    if NAVAL_ACTION.search(positive):
        return ["naval warships at sea", "warships firing naval guns or in active combat at sea"], True
    return list(dict.fromkeys(requirements))[:4], False


ACTION = re.compile(r"\b(?:running|walking|riding|repairing|firing|flying|landing|launch\w*|"
                    r"lifting|skating|rolling|dancing|swimming|spraying|pouring|cutting|"
                    r"working|driving|marching|climbing|warfare|combat|battle)\b", re.I)


LOOKALIKES = (
    (r"\b(?:rocket[s]? (?:launch\w*|lift\w* off|taking off|climbing)|liftoff)\b",
     ("a stationary rocket on a launch pad before ignition with a countdown clock",
      "a rocket standing still on its launch tower without a plume")),
    (r"\b(?:skating|skaters)\b",
     ("people walking on a paved park path", "sailors handling ropes on an aircraft carrier deck",
      "a group of people gesturing and jostling on a street")),
    (r"\b(?:steam locomotive|steam train)\b",
     ("a cannon firing in a cloud of smoke", "a locomotive parked in a train shed")),
    (r"\b(?:sprinklers?|sprinkler spray)\b",
     ("children doing exercises on dry grass", "children playing outdoors with no water spray")),
    (r"\b(?:mechanical watch|watch repair|watchmaking)\b",
     ("a machinist using a large machine tool", "hands operating a sewing machine")),
    (r"\b(?:airplane|aircraft|plane)\b.*\bmountains?\b",
     ("airplanes flying against a featureless sky", "an unoccupied view of a mountain landscape")),
)


class Ranker:
    def __init__(self, encoder, prompt, avoid):
        for pattern, replacement in ALIASES:
            prompt = re.sub(pattern, replacement, prompt, flags=re.I)
        positive, self.clauses, self.negatives = prompt_parts(prompt, avoid)
        self.check = next(((wanted, negatives) for pattern, wanted, negatives in VISUAL_CHECKS
                           if re.search(pattern, positive, re.I)), None)
        self.media_check = not GAME.search(positive)
        self.title_check = not re.search(r"\b(?:title cards?|credits|lettering|typography|subtitles|on.?screen text)\b", positive, re.I)
        self.cues = [cue for cue, pattern in VISUAL_TERMS.items() if re.search(pattern, positive, re.I)]
        subject = " ".join(subject_words(positive)[:7]) or positive
        self.has_subject = subject.casefold() != positive.casefold()
        self.requirements, self.naval_action = visual_requirements(positive)
        phrases = [positive, *([subject] if self.has_subject else []), *self.clauses, *self.negatives]
        variants = []
        for phrase in phrases:
            variants.extend([phrase, "a frame from a video showing " + phrase])
        checks = [self.check[0], *self.check[1]] if self.check else []
        if self.media_check or self.title_check:
            checks.append("live-action camera footage of real people and places")
        if self.media_check:
            checks.append("video game gameplay with a game interface")
        if self.title_check:
            checks.append("a full screen title card, the entire frame filled with written words and text")
        evidence = [f"a video shot showing {phrase}" for phrase in self.requirements]
        if evidence:
            evidence.append("a generic scene with no clear subject or action")
            if self.naval_action:
                evidence.append("naval warships cruising peacefully or docked in a harbor")
        confusers = next((other for pattern, other in LOOKALIKES if re.search(pattern, positive, re.I)), ())
        vectors = encoder.text([*variants, *checks, *evidence, *confusers])
        self.embeddings = vectors[:len(variants)]
        self.check_embeddings = vectors[len(variants):len(variants) + len(checks)] if checks else None
        begin = len(variants) + len(checks)
        self.requirement_embeddings = vectors[begin:begin + len(evidence)] if evidence else None
        self.counter_embeddings = vectors[begin + len(evidence):] if confusers else None
        self.prompt = positive
        self.action = bool(ACTION.search(positive))

    def rank(self, clip, windows, vectors):
        cosine = (vectors @ self.embeddings.T).reshape(len(vectors), -1, 2).mean(axis=2)
        scores = sigmoid((cosine - .125) * 17)
        rows = []
        cursor = 0
        checks = vectors @ self.check_embeddings.T if self.check_embeddings is not None else None
        alignment = archive_alignment(clip, self.prompt)
        wrong_navy = bool(self.naval_action and re.search(r"\b(?:us|u\.s\.|american)\s", self.prompt, re.I)
                          and re.search(r"\b(?:kriegsmarine|imperial japanese|german navy|japanese navy)\b",
                                        clip.get("title", ""), re.I)
                          and not re.search(r"\b(?:us navy|u\.s\. navy|american)\b", clip.get("title", ""), re.I))
        # Catalog dates can describe digitization, so only an explicit conflicting era is a veto.
        title = clip.get("title", "")
        incompatible_era = bool(re.search(r"\bworld war ii\b", self.prompt, re.I) and
                                re.search(r"\b(?:ww\s*1|world war i(?!i)|first world war)\b", title, re.I))
        signals = vectors @ self.requirement_embeddings.T if self.requirement_embeddings is not None else None
        if signals is not None:
            count = len(self.requirements)
            agreement = (signals[:, :count] - signals[:, count:count + 1]).min(axis=1) + .014
        else:
            agreement = np.full(len(vectors), .02, dtype=np.float32)
        if self.check:
            difference = checks[:, 0] - checks[:, 1:3].max(axis=1)
            agreement = np.minimum(agreement, difference + (.004 if self.action else .016))
            if self.counter_embeddings is not None:
                counter = (vectors @ self.counter_embeddings.T).max(axis=1)
                agreement = np.minimum(agreement, checks[:, 0] - counter - .003)
        if self.naval_action:
            agreement = np.minimum(agreement, signals[:, 1] - signals[:, -1] - .014)
        for window in windows:
            end = cursor + len(window["frames"])
            local = scores[cursor:end]
            check = checks[cursor:end] if checks is not None else None
            subjects = signals[cursor:end] if signals is not None else None
            cursor = end
            frame_fit = local[:, 0].copy()
            facet_start = 2 if self.has_subject else 1
            if self.has_subject:
                frame_fit = .78 * frame_fit + .22 * local[:, 1]
            frame_facets = local[:, facet_start:facet_start + len(self.clauses)]
            if frame_facets.size:
                frame_fit = .65 * frame_fit + .22 * frame_facets.mean(axis=1) + .13 * frame_facets.min(axis=1)
            if self.negatives:
                avoid = local[:, -len(self.negatives):].max(axis=1)
                frame_fit -= .32 * np.maximum(0, (avoid - .43) / .57)
            contrast = None
            if self.check:
                target = sigmoid((check[:, 0] - .125) * 17)
                contrast = sigmoid((check[:, 0] - check[:, 1:3].max(axis=1)) * 36)
                frame_fit = .67 * frame_fit + .20 * target + .13 * contrast
                frame_fit -= .16 * np.maximum(0, .54 - contrast)
            if self.media_check or self.title_check:
                base_index = 3 if self.check else 0
                live = check[:, base_index]
                if self.media_check:
                    gameplay = check[:, base_index + 1]
                    frame_fit -= .22 * np.maximum(0, sigmoid((gameplay - live) * 32) - .53)
                if self.title_check:
                    title_card = check[:, -1]
                    frame_fit -= .30 * np.maximum(0, sigmoid((title_card - live) * 40) - .56)
            grounding = None
            if subjects is not None:
                size = len(self.requirements)
                same_frame = subjects[:, :size]
                requirement_margin = same_frame - subjects[:, size:size + 1]
                grounding = .72 * sigmoid((same_frame - .125) * 17) + .28 * sigmoid(requirement_margin * 28)
                if self.naval_action:
                    action_margin = same_frame[:, 1] - subjects[:, -1]
                    grounding[:, 1] *= .72 + .28 * sigmoid(action_margin * 40)
                weakest = grounding.min(axis=1)
                frame_fit = .70 * frame_fit + .30 * weakest
            # Adjacent frames provide corroboration for longer shots without hiding short inserts.
            eligible = np.flatnonzero(agreement[end - len(local):end] >= 0)
            strongest = int(eligible[np.argmax(frame_fit[eligible])]) if eligible.size else int(np.argmax(frame_fit))
            fit = float(.82 * frame_fit[strongest] + .18 * frame_fit.mean())
            facets = frame_facets[strongest]
            signal = window["signal"]
            visual = {
                "monochrome": (1 - min(1, signal["chroma"] / .15), "Low color variation"),
                "color": (min(1, signal["chroma"] / .25), "Visible color"),
                "dark": (1 - min(1, signal["light"] / .6), "Low image brightness"),
            }
            if signal["change"] is not None:
                amount = min(1, signal["change"] / .16)
                visual.update(steady=(1 - amount, "Little frame-to-frame change"),
                              moving=(amount, "Strong frame-to-frame change"))
            detected = [visual[key] for key in self.cues if key in visual]
            if detected:
                fit *= .78 + .22 * float(np.mean([value for value, _ in detected]))
            evidence = [label for value, label in detected if value >= .64]
            if facets.size:
                evidence += [label for value, label in sorted(zip(facets, self.clauses), reverse=True)
                             if value >= .52][:2]
            if incompatible_era:
                lane = "weak"
            elif grounding is None:
                lane = "direct" if fit >= .42 else "weak"
            else:
                present = grounding[strongest]
                direct = present.min() >= .45 and fit >= .43
                supporting = present[0] >= .46 and fit >= .36
                lane = "direct" if direct else "supporting" if supporting else "weak"
                evidence += [label for label, match in zip(self.requirements, present) if match >= .50]
            if lane == "direct" and (wrong_navy or
                                     (contrast is not None and contrast[strongest] < .48)):
                lane = "supporting" if fit >= .38 and (wrong_navy or self.naval_action) else "weak"
            if lane == "direct" and self.naval_action and action_margin[strongest] < .006:
                lane = "supporting"
            frames = window["frames"]
            best_frame = frames[strongest]
            rows.append(dict(start=window["start"], end=window["end"], seek=best_frame["time"],
                             shot_start=window["shot_start"], shot_end=window["shot_end"], shot=window["shot"],
                             visual_score=round(100 * max(0, min(1, fit))),
                             score=round(max(0, min(100, 100 * fit + (alignment if lane == "direct" or alignment < 0 else 0)))),
                             frames=frames, still=best_frame["url"], cues=list(dict.fromkeys(evidence)), lane=lane,
                             frame_index=end - len(window["frames"]) + strongest,
                             embedding=vectors[end - len(window["frames"]) + strongest]))
        timestamps = np.array([frame["time"] for window in windows for frame in window["frames"]])
        verify(rows, timestamps, agreement, self.action)
        rows.sort(key=lambda row: ({"direct": 2, "supporting": 1, "weak": 0}[row["lane"]], row["score"]), reverse=True)
        if not rows:
            return None
        moments = []
        for lane, limit in (("direct", 10), ("supporting", 6), ("weak", 3)):
            accepted = []
            for row in rows:
                if row["lane"] != lane:
                    continue
                if any(abs(row["seek"] - prior["seek"]) < 15 or
                       (abs(row["seek"] - prior["seek"]) < 60 and row["embedding"] @ prior["embedding"] >= .965)
                       for prior in moments + accepted):
                    continue
                accepted.append(row)
                if len(accepted) >= limit:
                    break
            moments.extend(accepted)
        ordered = sorted(moments, key=lambda row: row["seek"])
        for position, row in enumerate(ordered):
            left = (row["seek"] + ordered[position - 1]["seek"]) / 2 if position else 0
            right = ((row["seek"] + ordered[position + 1]["seek"]) / 2
                     if position + 1 < len(ordered) else clip["duration"])
            if row["lane"] == "direct" and row["shot_end"] - row["shot_start"] >= 2:
                left = max(left, row["shot_start"])
                right = max(row["seek"], min(right, row["shot_end"]))
            start = max(left, min(row["seek"] - 10, right - 30))
            row["clip_start"] = round(start, 3)
            row["clip_end"] = round(min(right, start + 30), 3)
            row["key"] = str(round(row["seek"] * 1000))
            row["fingerprint"] = fingerprint(row.pop("embedding"))
            row.pop("frame_index", None)
        return {**clip, "score": rows[0]["score"], "moments": moments, "sampled": len(vectors)}
