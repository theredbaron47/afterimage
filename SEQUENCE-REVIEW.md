# Afterimage · first-page review

**Keep the baseline selected. Offer Verify consecutive frames as a beta.** On ten pinned reels it found 19 distinct usable ranges versus 13. On three held-out prompts it found only one extra usable clip and more than doubled the misses. A clean development score would overstate reliability on new requests.

## First ten direct results per prompt

Each cell gives **usable / returned (distinct)**. Seconds measure when the first usable beta reel was ready on the backend and when the full verified page was ready. Timing excludes browser polling. A dash means no confirmed match. Counts are summed by prompt, so both skating searches evaluate the same underlying reel.

| Brief | Existing | Raw 384 | Sequence beta | Sequence + 384 | First / done, s |
|---|---:|---:|---:|---:|---:|
| Rocket lifting off with exhaust | 2/2 (2) | 4/10 (4) | 4/4 (4) | 4/4 (4) | 5.64 / 5.66 |
| Outdoor ice skating | 1/1 (1) | 10/10 (1) | 1/1 (1) | 1/1 (1) | 0.67 / 0.74 |
| Busy black-and-white pedestrian streets | 6/9 (6) | 6/10 (6) | 9/10 (9) | 8/10 (8) | 0.86 / 0.95 |
| Steam locomotive rolling on rails | 1/1 (1) | 1/10 (1) | 1/1 (1) | 1/1 (1) | 0.79 / 0.83 |
| Speaking straight to camera indoors | 2/3 (2) | 3/10 (3) | 3/3 (3) | 3/3 (3) | 0.65 / 0.65 |
| Hands repairing a mechanical watch | 0/0 | 0/10 | 0/0 | 0/0 | — / 0.69 |
| Quiet monochrome street, little movement | 0/10 | 0/10 | 0/0 | 0/0 | — / 0.73 |
| Outdoor skating in New York in 1902 | 2/2 (1) | 10/10 (1) | 1/1 (1) | 1/1 (1) | 0.67 / 0.73 |
| **Development** | **14/28 (13)** | **34/80 (16)** | **19/20 (19)** | **18/20 (18)** | |
| Held out · horse-drawn street carriages | 3/5 (3) | 1/10 (1) | 3/10 (3) | 3/10 (3) | 1.87 / 1.96 |
| Held out · skating in Paris | 0/1 | 0/10 | 0/0 | 0/0 | — / 1.04 |
| Held out · astronaut in a space suit | 1/3 (1) | 3/10 (3) | 2/8 (2) | 2/10 (2) | 0.63 / 0.64 |
| **Held out** | **4/9 (4)** | **4/30 (4)** | **5/18 (5)** | **5/20 (5)** | |

## What changed at the cut

- The existing 15-second suppression hid real cuts. PREFIRE now has usable shots at 8.000, 9.933 and 12.767 seconds. TROPICS remains at 19.067. The studio presenter leads at 52.933, with separate cuts at 3.000 and 24.567. The former 39.967 lead shows an astronaut in a cabin.
- The Swedish street reel has a platform at 4:33.840 and an approaching locomotive at 4:33.874. The new range runs from 4:33.914 to 4:38.138, with the anchor at 4:36.877. This retains the known 4:37.878 evidence. The first pass also returned a smoky street vehicle and the side of a carriage. Contrast and relative action evidence moved both out of direct.
- The first pass split the rink into four hits. Grouping visually continuous fragments kept a single choice at 10.210. New York and 1902 have catalog evidence. Paris does not. The context check uses date text, common place names and capitalization heuristics. It can miss unfamiliar locations or misread a publication date.
- All predeclared development **shot identities** survived, including Chinatown at 26.417, the Swedish pedestrians and the tight launch. The exact frames and trims changed. The historical query lost a redundant rink hit. The busy-street query still includes a sparse view at 27.928. Quiet-street cuts were crowded, moving or unclear. Neither watch repair nor quiet streets has a positive control here, so abstention gives no evidence of recall.
- The held-out carriage page contains distant vehicles and crowds where the harness and carriage are unclear. The suited astronaut at 6.533 and suit fitting at 38.533 pass. The T-shirt at 39.967, pressure helmet without clear astronaut context, and red-jacket presenter fail. Raw 384 also finds a second spacewalk angle at 7.467 that the beta misses. These are object verification and ranking problems. A missing shot in a page does not prove a gap in archive coverage.

## Method and limits

[Protocol](review-set.json) freezes ten video hashes, eight development prompts, three withheld prompts, the budget and known targets. [Anchor judgments](review-labels.csv) give the actual source ID, time and trim for every return. Y means usable, R means usable repeat, and a dash means wrong or uncertain. Distinct cuts from one reel count separately. Fragmenting one uninterrupted rink view does not add variety. The previous four-result review used a different budget and variety rule.

Both paths saw the same staged sources. No catalog discovery or new backfill ran. The browser baseline applies its existing relative score floor and cross-reel fingerprint check. The beta checks consecutive FFmpeg source samples (typically about one second apart), local frame changes, query and lookalike margins, shot boundaries and catalog context. It also searches windows the baseline suppressed. Raw 384 uses the separate 108-shot index. The union maps 30 raw timestamps onto this wider set of eligible runs, allowing lower-confidence nominations and a ranking bonus. A 384-only instant without two eligible source samples cannot pass. Adding 384 recovered no missing labeled development target and cost roughly 0.3 seconds per warm lookup. It should stay optional.

Review used local video decodes at the anchor and roughly 0.6 seconds either side, plus enlarged checks at ambiguous cuts. These are sampled visual judgments by one reviewer. There was no continuous playback review of every trim, independent annotation or audio assessment. Subsecond inserts can be lost. The same ten reels were used for held-out prompts. After that check a separate 123-reel stress test prompted a stricter gate for known action lookalikes. It does not apply to the held-out carriage or suit prompts, and Paris already failed context. Development results were rerun. A fresh unseen corpus is still needed.

On the running 123-reel service the first locomotive hit took 9.58 s cold, finishing at 11.25 s. Skating took 0.36 / 2.93 s warm. Watch repair finished empty in 2.39 s. Those are API polling measurements. The browser polls about every 1.1 seconds. Five train candidates survived, including dark and distant views. Only the pinned ten reels received the full comparative review.

The live test used an isolated library with local copies. Verified search replacement, the train card and its 317-frame filmstrip, moving the in-point, saving, downloading a trimmed MP4, project retiming and rough-cut creation. The existing project test also rendered a two-clip silent MP4. Local file fixtures do not exercise remote archive playback or network failures.

## Repeat locally

Run from the Afterimage app directory on this workspace with its cached models, existing shot index and staged Qdrant store. The first two commands regenerate retrieval, contact sheets and timing data under `work/review-v2`. Changed anchors print as unreviewed until judged.

```sh
export HF_HOME="$PWD/../../work/models" AFTERIMAGE_OFFLINE=1 HF_HUB_OFFLINE=1
../../work/venv/bin/python review_search.py
../../work/venv/bin/python review_search.py --holdout
../../work/venv/bin/python -m unittest test_sequence
```
