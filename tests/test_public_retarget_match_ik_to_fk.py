"""Offline contracts for the FK pose to IK control pole placement."""
import ast
import math
import unittest
from pathlib import Path

STEP = Path(__file__).resolve().parents[1] / "UIs/RetargetSteps/Retarget_MatchIKToFK.py"


class Vec:
    def __init__(self, x, y, z):
        self.xyz = (x, y, z)

    def __add__(self, other):
        return Vec(*(a+b for a,b in zip(self.xyz, other.xyz)))

    def __sub__(self, other):
        return Vec(*(a-b for a,b in zip(self.xyz, other.xyz)))

    def __mul__(self, other):
        if isinstance(other, Vec):
            return sum(a*b for a,b in zip(self.xyz, other.xyz))
        return Vec(*(a*other for a in self.xyz))

    def __xor__(self, other):
        a,b,c = self.xyz
        d,e,f = other.xyz
        return Vec(b*f-c*e, c*d-a*f, a*e-b*d)

    def length(self):
        return math.sqrt(self*self)

    def normal(self):
        length = self.length()
        return self*(1.0/length) if length else Vec(0,0,0)


def solver():
    tree = ast.parse(STEP.read_text(encoding="utf-8"))
    names = {"_unit", "_project", "_pole_position"}
    env = {"math": math, "_EPS": 1e-8, "LABEL": "Match FK to IK"}
    exec(compile(ast.Module(body=[n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name in names],
        type_ignores=[]), str(STEP), "exec"), env)
    return env["_pole_position"]


class MatchFKToIKTests(unittest.TestCase):
    def setUp(self):
        self.solve = solver()
        self.axes = [Vec(1,0,0), Vec(0,1,0), Vec(0,0,1)]

    def test_bend_side_and_existing_distance(self):
        for sign in (-1,1):
            middle = Vec(2,sign*2,0)
            result = self.solve(Vec(0,0,0), middle, Vec(4,0,0),
                                Vec(2,sign*2,3), self.axes)
            self.assertAlmostEqual((result-middle).length(), 3)
            self.assertAlmostEqual(result.xyz[1], sign*5)
            self.assertAlmostEqual(result.xyz[2], 0)

    def test_straight_chain_keeps_existing_pole_side(self):
        result = self.solve(Vec(0,0,0), Vec(2,0,0), Vec(4,0,0),
                            Vec(2,0,-4), self.axes)
        self.assertEqual(result.xyz, (2,0,-4))

    def test_coincident_pole_fallback(self):
        result = self.solve(Vec(0,0,0), Vec(2,0,0), Vec(4,0,0),
                            Vec(2,0,0), self.axes)
        self.assertAlmostEqual((result-Vec(2,0,0)).length(), 2)

    def test_coincident_source_rejected(self):
        with self.assertRaisesRegex(ValueError, "coincident"):
            self.solve(Vec(0,0,0), Vec(0,0,0), Vec(4,0,0),
                       Vec(2,0,0), self.axes)


if __name__ == "__main__":
    unittest.main()
