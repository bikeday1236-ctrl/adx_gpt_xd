import unittest
from contextlib import closing

import numpy as np

from editor.project import edit, normalize
from editor.renderer import Engine


class Animation(unittest.TestCase):
    def test_ik(self):
        p = normalize(
            dict(
                format="square",
                duration=1,
                layers=[dict(solid="#ffee11", id="a"), dict(solid="#aa2277", id="b")],
            )
        )
        action = dict(
            op="ik",
            data=dict(
                ids=["a", "b"],
                origin=[0.5, 0.5],
                lengths=[0.2, 0.15],
                target={"keys": [dict(t=0, x=0.7, y=0.5), dict(t=1, x=0.6, y=0.6)]},
            ),
        )
        q = edit(p, [action])
        right = q["layers"][1]["keys"][-1]
        theta = np.radians(right["rotate"])
        tip = np.array([right["x"], right["y"]]) + 0.15 * np.array([np.cos(theta), np.sin(theta)])
        np.testing.assert_allclose(tip, [0.6, 0.6], atol=1e-4)

    def test_collision(self):
        p = normalize(
            dict(
                format="square",
                duration=0.7,
                layers=[dict(solid="#ffee11", id="a", x=0.3), dict(solid="#aa2277", id="b", x=0.7)],
            )
        )
        q = edit(
            p,
            [
                dict(
                    op="physics",
                    data=dict(
                        bodies=[dict(id="a", velocity=[0.45, 0]), dict(id="b", velocity=[-0.45, 0])],
                        gravity=[0, 0],
                        bounce=1,
                    ),
                )
            ],
        )
        x = [k["x"] for k in q["layers"][0]["keys"]]
        self.assertGreater(x[-1], 0.24)
        self.assertLess(x[-1], max(x))
        self.assertAlmostEqual(max(x), 0.45, delta=0.02)

    def test_morph(self):
        svg = '<svg viewBox="0 0 40 40"><path id="m" fill="#FFFFFF" d="M2 2 L10 2 L10 10 Z"/><circle id="eye" cx="10" cy="30" r="2"/></svg>'
        p = normalize(
            dict(
                format="square",
                duration=1,
                output="png",
                layers=[
                    dict(
                        svg=svg,
                        svg_tracks=dict(m={"to": "M2 2 L35 2 L35 35 Z"}, eye={"keys": [dict(t=1, r=8)]}),
                    )
                ],
            )
        )
        with closing(Engine(p, [], [], True)) as engine:
            a = engine.frame(0)
            b = engine.frame(0.99)
            self.assertGreater(b[:, :, 3].sum(), a[:, :, 3].sum() * 3)


class Graph(unittest.TestCase):
    def test_graph(self):
        p = normalize(
            dict(
                duration=1,
                layers=[
                    dict(
                        id="bg",
                        solid="#000000",
                        effects=[
                            dict(id="red", name="shader", code={"r": "1"}),
                            dict(id="green", name="shader", input="source", second="red", code={"g": "R"}),
                        ],
                    )
                ],
            )
        )
        p = edit(p, [dict(op="split", id="bg", at=0.5)])
        with closing(Engine(p, [], [], True)) as eng:
            for t in [0.25, 0.75]:
                self.assertEqual(tuple(eng.frame(t)[320, 180]), (0, 255, 0, 255))
        with self.assertRaises(ValueError):
            edit(p, [dict(op="update", id="red", data={"input": "green"})])

    def test_cache(self):
        import tempfile

        from editor.renderer import render

        p = normalize(
            dict(duration=2, layers=[dict(id="bg", solid="#204044"), dict(id="dot", text="a", start=1)])
        )
        q = edit(p, [dict(op="update", id="dot", data={"text": "b"})])
        with tempfile.TemporaryDirectory() as folder:
            r = render(p, [], folder, times=[0.2, 1.2])
            self.assertEqual(r["cache_hits"], 0)
            r = render(q, [], folder, times=[0.2, 1.2])
            self.assertEqual(r["cache_hits"], 1)
