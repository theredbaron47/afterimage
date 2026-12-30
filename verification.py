"""Local temporal evidence check and compact duplicate fingerprints."""
import numpy as np

_PROJECTION = np.random.default_rng(6).standard_normal((768, 128)).astype(np.float32)


def fingerprint(vector):
    if vector.size != _PROJECTION.shape[0]:
        return ""
    return np.packbits(np.einsum("i,ij->j", vector, _PROJECTION) >= 0).tobytes().hex()


def verify(rows, timestamps, agreement, action):
    """Check the anchor and nearby frames from the same shot; never borrow across a cut."""
    for row in rows:
        if row["lane"] != "direct":
            continue
        index = row.pop("frame_index")
        left = np.searchsorted(timestamps, max(row["shot_start"], row["seek"] - 1.6))
        # The first frame of the next shot belongs to that shot.
        right = min(np.searchsorted(timestamps, row["shot_end"]),
                    np.searchsorted(timestamps, row["seek"] + 1.6, side="right"))
        left, right = min(left, index), max(right, index + 1)
        sample = agreement[left:right]
        anchor = float(agreement[index])
        sustained = int(np.count_nonzero(sample >= 0))
        decisive = anchor >= (.028 if action else .020)
        passed = anchor >= 0 and (sustained >= 2 or decisive or not action)
        if not passed:
            row["lane"] = "supporting" if anchor >= -.015 else "weak"
            row["score"] = row["visual_score"]
            continue
        row["evidence_frames"] = sustained
        row["evidence_window"] = [round(float(timestamps[left]), 3), round(float(timestamps[right-1]), 3)] if right > left else [row["seek"], row["seek"]]
        row["score"] = max(0, min(100, row["score"] + min(4, sustained) - 2))
