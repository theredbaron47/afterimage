# Archival search training plan

## MVP baseline

Keep the frame index and local, pretrained scorer. Evaluate whether requested subjects and actions appear together at the returned timecode. Track direct matches separately from supporting footage. Pin the corpus and the baseline scores before any training. Keep the source, archive record, rights, exact match time and proposed trim with every reviewed result.

## Build the evaluation set

Start with 100–200 editor briefs across actions, period-specific subjects, everyday details and mood-led shots. Gather a few thousand audited prompt–clip pairs from footage cleared for this use. Include known hits buried in unrelated reels, duplicates, poor trims, plausible lookalikes and briefs with no usable footage.

Label each pair as direct, supporting, miss or uncertain. Record subjects and actions actually visible, the usable range, style fit, and available evidence for era, location or identity. Ask editors to compare pairs that both meet the brief to capture style preferences. Split by reel and duplicate-footage family before training to avoid leakage.

Track direct precision in the top 10, distinct usable clips in the top 30, known-shot recall, trim usability and search latency. Review misses by coverage, retrieval, ranking or trim. Report the results by prompt type as well as in aggregate.

## Train and deploy

1. Fine-tune a pretrained video-language reranker using temporally ordered frames, direct/support/miss labels and pairwise editor preferences. Include lookalikes from the MVP as hard negatives. Keep archival context as a distinct input so a keyword cannot replace visual evidence.
2. Compare the reranker with the offline MVP on held-out reels. Measure how often ranked clips satisfy all required details in the same interval and how much precision changed at the same result count.
3. Train the retrieval stage only if known hits frequently fail to enter the candidate pool. Expand the visual index when the relevant reels are absent. Treat trim failures as a separate localization task.
4. Run the new scorer alongside the baseline on reviewed briefs. Promote it after it improves precision and usable variety within the local latency budget. Retain the baseline as a fallback and add newly discovered errors to the next evaluation set.
