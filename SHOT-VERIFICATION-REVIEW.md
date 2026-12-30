# Shot verification review

I compared the previous scorer with the new same-shot evidence check on six edit prompts against the local index. For each query, I reviewed the lead clip from up to four distinct reels on each side, using three source frames around its suggested timecode. The numbers below are distinct-reel candidates above the app’s direct-match score floor, before interface duplicate suppression. This is a diagnostic on the existing footage and was used to tune the checks. It is not an independent accuracy estimate or a review of continuous playback for every clip.

| Edit prompt | Direct reel candidates before → after | Timecoded review |
| --- | ---: | --- |
| People ice skating | 6 → 2 | Central Park clearly matches at 0:09.209. The street crowd, park path, and carrier deck dropped out of the first four. The other returned reel still lacks clear evidence of skating. |
| Steam locomotive rolling along railroad tracks | 9 → 8 | The locomotive approaching on rails at 4:37.878 in *Street Scenes in Kristianstad and Karlshamn* remains the clearest shot. The gunfire shot at 5:03.463 dropped out of the first four. Other train shots remain available, but motion is harder to confirm in some. |
| Airplane flying over mountains | 10 → 6 | An aircraft and the mountains are visible together at 9:59.000 in the Alaska home movie. A mountain-only lead was displaced, but parked aircraft and an ambiguous miniature still surfaced. |
| Rocket lifting off with exhaust | 6 → 5 | Four distinct usable leads in the reviewed results. PREFIRE at 0:08.000, TROPICS at 0:19.067, Artemis II at 22:02.895, and Apollo 14 at 0:50.600. The Apollo 14 clip returned to the ignition sequence after adding a countdown lookalike check. |
| Hands repairing a mechanical watch | 3 → 1 | The sewing and food-research equipment dropped out. The remaining footage shows hands working on a small object, but the watch is too indistinct to confirm. |
| Kids running through lawn sprinklers | 10 → 4 | The fire-truck scene and a dry-yard group dropped out of the first four. None of the reviewed clips clearly shows kids running through a lawn sprinkler. |

The local verification pass checks the best frame against the prompt and its lookalikes, then looks for corroboration in nearby frames inside the same shot. Only sufficiently strong single-frame evidence can carry an action match without neighboring support. This is still an estimate from indexed frames. A dedicated video verifier or better footage coverage is needed for some small objects, subtle motion and narrow prompts.
