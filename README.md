# Afterimage

Search public video catalogs from the Internet Archive, the Library of Congress, NASA’s Image and Video Library, and Wikimedia Commons. Prelinger has its own toggle, and the Internet Archive toggle covers its other moving-image collections. Results rank individual moments from the footage, show the frames behind each score and link to the archive’s published files.

## Run it

On this Mac, open [Start-Afterimage.command](Start-Afterimage.command) or run it in Terminal. Then go to [Afterimage](http://127.0.0.1:8765/). Leave Terminal open while using the app.

```sh
./Start-Afterimage.command
```

For a fresh install, use a supported 64-bit Python 3.9–3.12 build and an internet connection. The launcher installs the Python dependencies and FFmpeg in a virtual environment. The first index or search downloads about 1.5 GB of model weights. The model runs locally and needs several GB of free RAM and disk. The launcher reuses the preinstalled workspace model and dependencies when available.

## Build coverage without search terms

Open **Build the shot index**.

- **Index next collection batch** pulls the next three records from each selected collection without using a search prompt. It remembers the next catalog page for each collection.
- **Index previously found reels** upgrades reels from the earlier sparse index, in batches of up to three per selected collection.
- **Index these reels** accepts up to five archive item links, one per line. Use it to add a particular reel or retry a failed source.
- When a reel finishes, its shots are saved locally and are available for later searches. Reels being indexed appear in the progress list, along with archive errors when a reel cannot be decoded. Indexing longer films can take several minutes, depending on the archive and computer.

## Search and use a match

Describe the subject and the way you want the shot to feel. Comma-separated cues can describe lighting, motion or texture. Use **Avoid** for elements such as crowds or title cards.

**Live archive catalogs** is the default for Search footage. Each prompt discovers records across the five selected collections and analyzes footage from those results. **Indexed footage only** searches the local visual index. The separate SigLIP panel searches its own local index. Automatic rough cuts use their own discovery path.

The live search follows result pages for the brief and alternate subject phrases until each provider exhausts its results or reports an error. It ranks records by catalog text, resolves playable files and builds timestamped clips after analyzing each video. Progress lists the records found and reels analyzed. Newly analyzed reels are cached for later use. Searches can take substantial time for broad prompts. Provider errors and incomplete coverage appear beside the source.

Each reel card groups distinct, timestamped clip options of up to about 30 seconds. The preview uses the proposed in/out points and shows the time of the highest-scoring frame. Use **Save clips to** to choose the library or a project, then save clips directly from their cards. **MP4** renders the chosen range as an individual silent video.

Download an **Original file** when the source identifies it. If a file opens in a new tab, use the browser’s **Save As** command. **Check resolution** probes dimensions that the archive did not list. The app leaves published files at their source dimensions. Each result links to the item’s rights and credit information.

## Library and projects

Open a result and choose **Full source** or set **Start** and **End** in seconds for a selection. Clicking a matched moment fills those fields from its time range. Use the playhead buttons to refine the edit. Save to the library alone, or choose an existing project as the destination.

**Library & projects** keeps saved footage and previous projects on this device. Saved items are source-backed and retain their range, archive record, rights information, and available original file links. Create a project to collect and reorder clips. **Download project file** saves a JSON manifest with the ordered source URLs and edit points.

**Assemble silent MP4** is optional. It trims the source-backed clips and joins them with straight cuts, in project order or highest-vibe order. Encoded project videos are 1280 × 720 at 30 fps, with the source aspect ratio preserved. They remain available under the project’s videos. Original archive files are still available through their source links.

## Build a rough cut

Open **Build a rough cut from a brief** and describe the sequence in order. Use phrases such as “open with,” “then,” and “end with,” or put each scene on a separate line. Set a target length from 10 to 900 seconds. Afterimage searches by scene, selects distinct shots, and creates a draft project. The draft can be shorter when there is not enough matching footage.

Open the draft to preview the sequence without rendering it. Use **Edit trim** to adjust each clip, reorder clips, remove clips, or add new ones from any result. The draft stays in Projects until you choose to assemble an MP4.

## How shot indexing works

FFmpeg decodes each accessible video from beginning to end. The index keeps frames at detected cuts and at roughly one-second intervals within shots. It records the original video timestamps. SigLIP 2 embeds the retained images, and the ranker checks the whole prompt plus individual subject and action cues against the same frames. Supporting footage gets its own view. These are estimated visual judgments and can still miss or misclassify shots. The local index keeps each reel’s frame features and small stills so later queries don’t need to decode the reel again.

An indexed reel has full timeline coverage at the sampling cadence. A short event within a continuous take can still fall between indexed frames, and subtle cuts or dissolves can be missed or split imprecisely. Archive-wide coverage grows as reels are indexed. Unindexed reels are discoverable through the catalog or direct links.

## Sources

- [Internet Archive advanced search and item metadata](https://archive.org/developers/)
- [Library of Congress JSON API](https://www.loc.gov/apis/json-and-yaml/)
- [NASA Image and Video Library API](https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf)
- [SigLIP 2 model](https://huggingface.co/google/siglip2-base-patch16-224)

- [Wikimedia Commons video and file metadata](https://commons.wikimedia.org/wiki/Commons:Video)

[Search training plan](SEARCH-TRAINING-PLAN.md)

## Background catalog indexing

Open **Build the shot index** and choose **Index selected catalogs in background**. The worker follows public catalog continuations independently of search terms. It remembers both the source checkpoint and the pending reels, and it resumes when Afterimage is reopened. **Pause background indexing** preserves that progress. The worker starts one reel at a time and yields between reels when a search, draft or import is active.

The crawler follows Internet Archive identifier ranges, Library of Congress result pages, NASA year partitions and Wikimedia Commons file continuation. Some sources may stop at a provider limit or fail to expose playable files. A page with a record lookup error remains at its checkpoint, and individual decoding failures are recorded as deferred. A finished catalog traversal and a complete visual index are different coverage measures.

Short subject queries give extra weight to relevant catalog text after the visual match check. Style-heavy queries lean on the actual frames. Every search still checks the selected sources' existing shot index, including reels with unrelated catalog wording.

## SigLIP 384 shot search

The **SigLIP shot search** panel uses Google’s `google/siglip-so400m-patch14-384` checkpoint and a separate embedded Qdrant index. The existing archive search and its older vectors remain available. Select **Start archive shot indexing** to backfill already discovered reels and automatically pick up new reels as existing discovery commits them. The opt-in survives a restart. The visual query only searches shots that have completed this separate pipeline.

PySceneDetect’s AdaptiveDetector detects cuts. A shot contributes its midpoint and, if it exceeds five seconds, its first and last frames. Search uses cosine similarity and returns the best matching keyframe per shot. Numbered time ranges use PySceneDetect/OpenCV’s frame timeline, so variable-frame-rate sources may need independently verified edit points.

Use `GET /search?query=hazy%201970s%20golden%20hour%20highway&limit=10`, or `POST /search` with JSON fields `query` and optional `limit` (1–100). Results include `media_id`, `file_path`, `start_time`, `end_time`, `keyframe_timestamp`, and cosine `score`. `GET /api/semantic` reports progress.

To smoke-test on your own files using an isolated store:

```sh
python semantic_cli.py /path/to/videos --cache /path/to/scratch-cache --query "a rocket lifting off" --limit 5
```

Run it again to verify an unchanged file is skipped, or pass `--force` to re-index. To populate the same store used by the app, stop the app and point `--cache` to its server cache. Embedded Qdrant is owned by one process at a time. The launcher in this workspace uses `work/index` for index and project storage and `work/models` for model weights. Use the same `HF_HOME` with the CLI to reuse those weights. First-time inference downloads a multi-gigabyte checkpoint and may be slow on CPU.

- [Google SigLIP model and Transformers usage](https://huggingface.co/google/siglip-so400m-patch14-384)
- [PySceneDetect AdaptiveDetector](https://www.scenedetect.com/docs/api/detectors.html)

## Optional sequence verification

Select **Verify consecutive frames · Beta** in the normal search form. For a local-only query also select **Search indexed reels only**. Clear the beta checkbox to use the original ranker. During checking, only completed reel results appear. Direct matches shows the first ten qualifying clips, Supporting footage keeps uncertain candidates separate, and All clips exposes additional scored ranges. This option uses the existing local frame index. The separate SigLIP panel and archive indexing settings stay unchanged.

See the [first-page audit and reproduction commands](SEQUENCE-REVIEW.md).
