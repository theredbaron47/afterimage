# Afterimage search benchmark

Eight prompts against the local archival index. I reviewed up to four top-ranked clips per prompt using three timecoded frames around each suggested match. I counted clear visual matches as usable and excluded uncertain cases. The candidate counts are the app’s automatic direct-match totals, not human-verified clips. This is a small diagnostic on footage already indexed, not an archive-wide or held-out evaluation.

| Prompt | Clear matches checked before → after | Auto candidates before → after | What the review showed |
|---|---:|---:|---|
| People ice skating | 2/4 → 2/4 | 6 → 6 | Both clear matches are from the same Central Park reel. Miscellaneous crowds and people on a deck can still look like skating to the model. |
| Rocket lifting off with exhaust | 4/4 → 4/4 | 30 → 29 | Visible exhaust and launch or ascent in the reviewed clips. Two picks come from the same Artemis reel. |
| WWII US naval warfare | 1/4 → 2/4 | 75 → 55 | Clearly conflicting foreign-navy titles moved out of direct results. A convoy and a deck shot still ranked alongside active combat. All four after picks are from the same reel. |
| Quiet black-and-white city streets | 1/4 → 1/4 | 40 → 40 | Strong street imagery sometimes appears inside a reel with an unrelated title. Traffic and visible activity still outrank quieter cuts. |
| Hands repairing a mechanical watch | 0/4 → 0/2 | 33 → 2 | Most machining lookalikes were removed. The remaining close-up is too indistinct to verify a watch; the other shows sewing. |
| Kids running through lawn sprinklers | 0/4 → 0/4 | 14 → 13 | The top clips show outdoor activity without clearly visible sprinkler spray. |
| Steam locomotive rolling along tracks | 2/4 → 2/4 | 24 → 26 | Real steam locomotives surfaced. A gun firing through smoke remains a misleading result. |
| Airplane flying over mountains | 1/4 → 1/4 | 44 → 20 | The known airplane against mountains stayed first and an aerial-only result dropped. Some remaining shots have a plane without clear mountain context, or vice versa. |

That is 11 clear clips in 32 baseline checks and 12 in 30 after the change. Repeated picks count as reviewed clips in these figures, so the figures overstate editorial variety. The strongest gains were rejecting clearly conflicting naval context and removing much of the noise on narrow prompts. The review did not establish that retrieval is complete.

The main remaining failures are motion ambiguity, confusing small objects with visually similar tools, and matching parts of a prompt across a sequence instead of confirming them together. Shorter shot-bounded excerpts help keep nearby unrelated footage out of otherwise useful matches. A later evaluation should play every final candidate continuously and audit a fixed held-out set.
