import asyncio
import copy
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw

from editor.audio import analyze, decode, features
from editor.effects import blend, chain, transition
from editor.expressions import context, evaluate, parse, shader
from editor.graphics import export_subtitles, subtitles
from editor.legacy import ApiError, timeline
from editor.media import Reader, ff, inspect, motion, probe
from editor.motion import clock, ease, param
from editor.presets import STYLES, build
from editor.project import BLENDS, EFFECTS, TRANSITIONS, edit, normalize
from editor.renderer import Engine, render
from editor.store import Store, commit, step


def scene():
    return normalize(
        {
            "duration": 4,
            "layers": [
                {"id": "bg", "solid": "#345678"},
                {
                    "id": "car",
                    "solid": "#FF0000",
                    "width": 0.2,
                    "keys": [{"t": 0, "x": 0.2}, {"t": 4, "x": 0.8, "ease": "linear"}],
                    "effects": [{"id": "tone", "name": "shader", "code": {"g": "u"}}],
                },
            ],
        }
    )


class Unit(unittest.TestCase):
    def test_migration(self):
        old = json.loads(Path("timeline.json").read_text())
        meta = [{"kind": "video", "duration": 7}, {"kind": "photo"}]
        p = normalize(old, meta)
        self.assertEqual(normalize(p, meta), p)
        self.assertEqual(p["version"], 2)
        self.assertEqual(p["layers"][0]["asset"], "file1")
        self.assertNotIn("id", old["layers"][0])

    def test_ids_split_phase(self):
        p = scene()
        orig = copy.deepcopy(p)
        q = edit(
            p,
            [
                dict(op="split", id="car", at=2, new_id="later"),
                dict(op="update", id="tone", data={"strength": 0.45}),
            ],
        )
        self.assertEqual(q["layers"][2]["phase"], 2)
        self.assertNotEqual(q["layers"][2]["effects"][0]["id"], "tone")
        self.assertEqual(q["layers"][2]["span"], 4)
        self.assertEqual(p, orig)
        with closing(Engine(p, [], [], True)) as a, closing(Engine(q, [], [], True)) as b:
            self.assertTrue(np.array_equal(a.frame(3), b.frame(3)))

    def test_atomic_and_ripple(self):
        p = scene()
        with self.assertRaises(ValueError):
            edit(p, [dict(op="delete", id="car"), dict(op="delete", id="missing")])
        self.assertEqual(len(p["layers"]), 2)
        q = edit(p, [dict(op="range", start=1, end=2, ripple=True)])
        self.assertEqual(q["duration"], 3)
        with closing(Engine(p, [], [], True)) as a, closing(Engine(q, [], [], True)) as b:
            self.assertTrue(np.array_equal(a.frame(2.2), b.frame(1.2)))
        q = edit(
            p,
            [
                dict(op="duplicate", id="car", data={"id": "c2"}),
                dict(op="trim", id="c2", start=1, end=2),
                dict(op="move", id="c2", start=2, track=3),
            ],
        )
        self.assertEqual(q["layers"][2]["end"], 3)
        self.assertEqual(q["layers"][2]["track"], 3)

    def test_bounds(self):
        for p in [
            dict(layers=[dict(file=-1)]),
            dict(layers=[dict(text="a", id="a", parent="a")]),
            dict(layers=[dict(text="a")], duration=91),
            dict(layers=[dict(svg='<svg><image href="file:x"/></svg>')]),
            dict(layers=[dict(text="abc")], fps=float("nan")),
            dict(layers=[dict(scene="x")], scenes={"x": {"layers": [dict(scene="x")]}}),
        ]:
            with self.assertRaises((ValueError, ApiError)):
                normalize(p)

    def test_no_phantom_beat(self):
        tone = np.sin(np.arange(48000) * 2 * np.pi * 330 / 12000)
        _, analysis = features(tone[:, None], 12000)
        self.assertIsNone(analysis["bpm"])
        self.assertLessEqual(len(analysis["beats"]), 1)

    def test_math(self):
        env = context(1, 2, 25, 100, 100)
        self.assertAlmostEqual(param({"keys": [dict(t=2, x=6, ease="linear")]}, "x", env), 3)
        self.assertAlmostEqual(clock({"ramp": [dict(t=2, speed=3)]}, 1), 1.5)
        self.assertAlmostEqual(clock({"ramp": [dict(t=2, speed=3)]}, 3), 7)
        self.assertAlmostEqual(ease(0.5, [0.42, 0, 0.58, 1]), 0.5, places=4)
        self.assertEqual(evaluate("clamp(2*p,0,1)", env), 1)
        for s in [
            'open("data")',
            '__import__("os")',
            "r.__class__",
            "[r]",
            "r[0]",
            "1**999",
            "(lambda:0)()",
            "1e999",
            "r" * 370,
            "sin(1,2)",
            "x+" * 65 + "1",
        ]:
            with self.assertRaises(ValueError, msg=s):
                parse(s, True)
        with self.assertRaises(ValueError):
            evaluate("1/0", env)

    def test_pixels(self):
        x = np.zeros((202, 33, 4), np.uint8)
        x[:, :, 1] = 255
        x[:, :, 3] = 255
        prev = np.full_like(x, 90)
        other = np.full_like(x, 120)
        out = shader(
            x,
            {"r": "u", "g": "prev_r(u,v)", "b": "next_r(u,v)", "a": "v"},
            context(0, 1, 25, 33, 202),
            prev,
            other,
        )
        self.assertEqual(tuple(out[-1, -1]), (255, 90, 120, 255))
        self.assertEqual(out[0, 0, 0], 0)

    def test_effects_transitions_and_blends(self):
        src = np.random.default_rng(1).integers(0, 255, (64, 96, 4), dtype=np.uint8)
        src[:, :, 3] = 255
        env = context(0.4, 1, 24, 96, 64)
        for name in sorted(EFFECTS):
            fx = {"name": name, "id": "a"}
            if name == "custom":
                fx["code"] = {"brightness": "0.1"}
            if name == "shader":
                fx["code"] = {"b": "r"}
            if name == "inpaint":
                fx["mask"] = {"width": 0.3}
            with self.subTest(fx=name):
                history = {}
                for _ in range(2):
                    out, _ = chain(src, {"effects": [fx]}, env, history, "layer", None)
                    self.assertEqual(out.shape, src.shape)
                    self.assertEqual(out.dtype, np.uint8)
        for name in TRANSITIONS - {"fade", "slide", "pop"}:
            a = transition(src, 255 - src, name, 0.4, env, {"r": "R"})
            self.assertEqual(a.shape, src.shape)
        for mode in BLENDS:
            self.assertEqual(blend(src, src, 0.4, mode).shape, src.shape)

    def test_subtitles(self):
        p = normalize(dict(layers=subtitles("1\n00:00:00,120 --> 00:00:01,400\nТест\nновая строка")))
        for ass in (True, False):
            q = subtitles(export_subtitles(p, ass))
            self.assertEqual(q[0]["text"], "Тест\nновая строка")
            self.assertEqual(q[0]["start"], 0.12)

    def test_templates(self):
        p = scene()
        for name in STYLES:
            new = edit(p, build(p, name, "Тест"))
            with closing(Engine(new, [], [], True)) as engine:
                self.assertEqual(engine.frame(0.25).shape[2], 4)

    def test_store(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            key = (1, 2, 3)
            obj = SimpleNamespace(file_id="file", file_size=100)
            p = dict(items=[("photo", obj)], plans=[], redo=[])
            commit(p, scene())
            commit(p, edit(p["plans"][0], [dict(op="delete", id="car")]))
            self.assertTrue(step(p))
            db = Store(path)
            db.save(key, p)
            db.db.close()
            db = Store(path)
            for wrong in [(2, 2, 3), (1, 7, 3), (1, 2, 4)]:
                self.assertIsNone(db.load(wrong))
            other = db.load(key)
            self.assertEqual(other["items"][0][1].file_id, "file")
            self.assertTrue(step(other, True))
            self.assertEqual(len(other["plans"][-1]["layers"]), 1)
            db.clear(key)
            self.assertIsNone(db.load(key))
            db.db.close()


class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = cls.tmp.name
        root = Path(cls.folder)
        src = root / "v.mp4"
        second = root / "second.mp4"
        photo = root / "pic.png"
        beat = root / "music.wav"
        ff(
            "-f",
            "lavfi",
            "-i",
            "color=red:s=240x140:r=20:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=240x140:r=20:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "2:a",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            src,
        )
        ff("-f", "lavfi", "-i", "color=yellow:s=240x140:r=20:d=2", "-c:v", "libx264", second)
        im = Image.new("RGB", (200, 200), "lime")
        ImageDraw.Draw(im).rectangle((35, 35, 165, 165), fill="magenta")
        im.save(photo)
        ff("-f", "lavfi", "-i", r"aevalsrc=sin(2*PI*90*t)*exp(-28*mod(t\,0.5)):d=3", beat)
        cls.files = [
            ("video", str(src), None),
            ("video", str(second), None),
            ("photo", str(photo), None),
            ("sound", str(beat), None),
        ]
        cls.meta = inspect(cls.files)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_detection(self):
        self.assertAlmostEqual(motion(self.files[0][1], 2)["cuts"][0], 1, delta=0.11)
        a = analyze(self.files[3][1], 3)
        self.assertAlmostEqual(a["bpm"], 120, delta=6)

    def test_tracking(self):
        path = str(Path(self.folder) / "pattern.avi")
        enc = cv.VideoWriter(path, cv.VideoWriter_fourcc(*"MJPG"), 10, (240, 160))
        block = np.random.default_rng(77).integers(0, 255, (40, 40, 3), dtype=np.uint8)
        for i in range(15):
            frame = np.zeros((160, 240, 3), np.uint8)
            frame[45:85, 20 + 4 * i : 60 + 4 * i] = block
            enc.write(frame)
        enc.release()
        keys = motion(path, 1.5, [0.08, 0.26, 0.18, 0.3])["keys"]
        self.assertAlmostEqual(keys[-1]["x"] - keys[0]["x"], 56 / 240, delta=0.02)

    def test_time_and_range(self):
        p = dict(
            format="horizontal",
            duration=1.6,
            layers=[
                dict(file=1, offset=0.6, fit="cover"),
                dict(file=2, width=0.45, start=0.6, end=1.2),
                dict(file=3, width=0.15, remove_bg="chroma", start=0.8, end=1),
            ],
            audio=[dict(file=4, volume=0.4)],
        )
        r = render(p, self.files, self.folder, preview=True)
        self.assertEqual(r["frames"], 24)
        rd = Reader(r["path"], 320)
        for t, expected in [
            (0, (255, 0, 0)),
            (0.48, (0, 0, 255)),
            (0.67, (255, 255, 0)),
            (0.87, (255, 0, 255)),
            (1.27, (0, 0, 255)),
        ]:
            img = rd.at(t)
            np.testing.assert_allclose(img[90, 160, :3], expected, atol=15)
        rd.close()
        r = render(p, self.files, self.folder, True, start=0.6, end=1.2)
        self.assertAlmostEqual(probe(r["path"])["duration"], 0.6, delta=0.06)
        self.assertTrue(probe(r["path"])["audio"])

    def test_reverse_freeze_loop(self):
        for options, t, c in [({"reverse": True}, 0, 2), ({"freeze": 1.2}, 0.2, 2), ({"loop": True}, 2.1, 0)]:
            p = normalize(dict(duration=3, layers=[dict(file=1, end=3, mute=True, **options)]), self.meta)
            with closing(Engine(p, self.files, self.meta, True)) as engine:
                self.assertGreater(engine.frame(t)[320, 180, c], 230)

    def test_local_edit(self):
        p = scene()
        p["layers"] = p["layers"][:1]
        fx = dict(
            op="effect",
            id="bg",
            data={
                "name": "shader",
                "code": {"r": "1"},
                "mask": {"type": "ellipse", "width": 0.3, "height": 0.3},
            },
        )
        q = edit(p, [fx])
        with closing(Engine(p, [], [], True)) as old, closing(Engine(q, [], [], True)) as new:
            a, b = old.frame(0.5), new.frame(0.5)
            self.assertTrue(np.array_equal(a[:170], b[:170]))
            self.assertEqual(b[320, 180, 0], 255)

    def test_matte_comparison(self):
        for mode in ("edge", "chroma"):
            p = dict(format="square", output="png", layers=[dict(file=3, remove_bg=mode)])
            paths = [
                asyncio.run(timeline(p, self.files, self.folder, True)),
                render(p, self.files, self.folder, True)["path"],
            ]
            for path in paths:
                with Image.open(path) as im:
                    self.assertLess(im.getpixel((10, 10))[3], 5)
                    self.assertGreater(im.getpixel((320, 320))[3], 245)

    def test_audio_timing(self):
        p = dict(
            duration=1.3,
            layers=[dict(solid="#789abc")],
            audio=[dict(file=4, start=0.35, offset=0, volume=0.8, high=1, pitch=1, compress=True)],
        )
        r = render(p, self.files, self.folder, True)
        pcm = decode(r["path"], 12000, 0, 1.3)
        self.assertLess(abs(pcm[:3000]).max(), 0.01)
        self.assertGreater(abs(pcm[4050:5500]).max(), 0.1)

    def test_svg_scene(self):
        p = dict(
            output="png",
            format="square",
            layers=[dict(scene="s")],
            scenes={
                "s": dict(
                    layers=[
                        dict(
                            svg='<svg viewBox="0 0 50 50"><circle cx="25" cy="25" r="18" fill="#67ffc7"/></svg>'
                        )
                    ]
                )
            },
        )
        r = render(p, [], self.folder, True)
        with Image.open(r["path"]) as im:
            self.assertEqual(im.getpixel((0, 0))[3], 0)
            self.assertGreater(im.getpixel((320, 320))[3], 250)

    def test_gif(self):
        p = dict(duration=0.4, mode="FAST", output="gif", layers=[dict(particles="stars", count=50)])
        r = render(p, [], self.folder)
        with Image.open(r["path"]) as gif:
            self.assertGreater(gif.n_frames, 2)

    def test_legacy_same_inputs(self):
        p = dict(
            duration=0.8,
            format="horizontal",
            layers=[dict(file=1, offset=0.6), dict(file=3, start=0.25, end=0.6, width=0.3)],
        )
        paths = [
            asyncio.run(timeline(p, self.files, self.folder, True)),
            render(p, self.files, self.folder, True)["path"],
        ]
        for path in paths:
            meta = probe(path)
            self.assertTrue(meta["audio"])
            self.assertAlmostEqual(meta["duration"], 0.8, delta=0.08)
            rd = Reader(path, 320)
            for t, c in [(0, 0), (0.7, 2)]:
                self.assertGreater(rd.at(t)[90, 160, c], 220)
            rd.close()
