"""Дисковый кэш черновиков живёт в приватной папке одного задания."""

import json
from hashlib import sha256
from pathlib import Path

import cv2 as cv


class DraftCache:
    def __init__(self, folder, p, files, engine):
        self.root = Path(folder) / "preview-cache"
        self.root.mkdir(exist_ok=True)
        self.hits = 0
        self.p = p
        self.engine = engine
        self.stamp = [
            (str(path), Path(path).stat().st_mtime_ns, Path(path).stat().st_size) for _, path, _ in files
        ]
        text = json.dumps(p)
        self.enabled = not any(k in text for k in ("prev_", '"trails"', '"glitch_hold"', '"stabilize_mask"'))
        self.budget = 96 * 1024**2 - sum(i.stat().st_size for i in self.root.glob("*.png"))

    def key(self, t):
        # Неактивные слои не влияют на текущий кадр. Аудио учитывается через огибающие микса.
        p = self.p
        local = {k: v for k, v in p.items() if k not in ("layers", "audio", "effects")}
        for name in ("layers", "effects"):
            local[name] = [
                o for o in p.get(name, []) if o.get("start", 0) <= t + 1e-8 < o.get("end", p["duration"])
            ]
        signals = self.engine.signals
        sig = signals[min(int(t * 50), len(signals) - 1)].tolist()
        payload = [self.stamp, local, t, sig, self.engine.edge, self.engine.fps]
        return self.root / (sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest() + ".png")

    def frame(self, t, inspect):
        if not self.enabled:
            return self.engine.frame(t, inspect)
        path = self.key(t)
        if path.exists():
            img = cv.imread(str(path), cv.IMREAD_UNCHANGED)
            if img is not None:
                self.hits += 1
                if inspect:
                    self.engine.check.frame(img, t, self.engine.alpha)
                    report = path.with_suffix(".json")
                    if report.exists():
                        self.engine.check.issues.update(json.loads(report.read_text()))
                return img
        issues = self.engine.check.issues.copy()
        img = self.engine.frame(t, inspect)
        if self.budget > img.nbytes and inspect:
            if cv.imwrite(str(path), img, [cv.IMWRITE_PNG_COMPRESSION, 1]):
                self.budget -= path.stat().st_size
                path.with_suffix(".json").write_text(json.dumps(sorted(self.engine.check.issues - issues)))
        return img
