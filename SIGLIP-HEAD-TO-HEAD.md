# SigLIP head-to-head

I ran seven editing prompts against the same ten complete, locally staged archive reels. The SigLIP 384 run built a separate Qdrant index with **108 detected shots and 168 keyframes**. The current-search run used its existing shot index for exactly those reels. Live catalog discovery was off for both sides, and the production index was not backfilled. Three candidate reels could not be staged because the archive rate-limited the requests. They were excluded from both sides.

I reviewed the first four results per prompt or all results if fewer than four were shown. For each result, I inspected decoded source frames at the suggested timecode and about 0.65 seconds on either side. A clear match had to show the requested subject and action at the anchor. Ambiguous cuts counted as misses. A distinct clip had to offer a different moment or composition suitable for an edit. Adjacent fragments of the same view and repeated cuts back to the same speaker counted once. This is a timecoded frame review, not continuous playback of every returned range.

| Prompt | Current search usable / returned | SigLIP 384 usable / returned | Distinct usable, current → SigLIP |
| --- | ---: | ---: | ---: |
| Rocket lifting off with a visible exhaust plume | 2 / 2 | 4 / 4 | 2 → 3 |
| People ice skating outdoors | 1 / 1 | 4 / 4 | 1 → 1 |
| Busy black-and-white city streets with pedestrians | 3 / 4 | 3 / 4 | 3 → 3 |
| Steam locomotive rolling along railroad tracks | 1 / 1 | 1 / 4 | 1 → 1 |
| A person speaking straight to camera indoors | 2 / 3 | 3 / 4 | 1 → 1 |
| Hands repairing a mechanical watch | 0 / 0 | 0 / 4 | 0 → 0 |
| Quiet black-and-white street with little movement | 0 / 4 | 0 / 4 | 0 → 0 |
| **Total** | **9 / 15** | **15 / 28** | **8 → 9** |

## What the timecodes showed

- **Rocket liftoff.** Both searches returned PREFIRE and TROPICS. SigLIP also surfaced a tighter PREFIRE shot at **0:09.833**, distinct from the wider launch. It filled three of its four slots with the same launch.
- **Street footage.** Both found crowded streets. SigLIP added *Scene in Chinatown* at **0:14.420**, while the current search clustered its top leads in the Swedish street reel. Variety across source reels improved on this prompt.
- **Skating.** At **0:04.600**, **0:05.810**, **0:09.010**, and **0:23.920**, SigLIP showed the same Central Park rink and essentially the same view. Its four correct hits supplied one editorial choice.
- **Locomotive.** The current search hit the train on rails at **4:37.878**. SigLIP found the same moving train near **4:33.870**, but its runner-up at **4:33.840** was just before the cut and showed people on a platform. The last two hits were street footage.
- **Direct-to-camera speaker.** SigLIP put the presenter first at **0:52.930**, improving on the current search’s first anchor in astronaut B-roll. Its other clear hits mostly repeated the same speaker and setup.
- **No usable match.** The current search returned nothing for watch repair. SigLIP returned rocket-engine machinery and a city street. Neither pipeline found a confident quiet-street moment in the inspected results, and SigLIP surfaced a title card.

## Decision

Keep the current search as the default first page. Test SigLIP as a second candidate supplier, then pass its candidates through the same timestamp verification, near-duplicate grouping and minimum-evidence gate. Measure whether that candidate union adds usable clips without filling empty pages with lookalikes. This compares the two shipped pipelines, including different shot sampling and filtering, so it cannot isolate whether either embedding model alone is better.
