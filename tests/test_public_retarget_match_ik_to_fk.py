"""Offline contracts for the two-segment IK goal and pole solver."""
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
    names = {"_unit", "_project", "_solve_two"}
    env = {"math": math, "_EPS": 1e-8, "LABEL": "Match IK to FK"}
    exec(compile(ast.Module(body=[n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name in names],
        type_ignores=[]), str(STEP), "exec"), env)
    return env["_solve_two"]


class MatchIKToFKTests(unittest.TestCase):
    def setUp(self):
        self.root = Vec(0,0,0)
        self.initial = [self.root, Vec(3,0,0), Vec(7,0,0)]
        self.solve = solver()

    def test_reachable_goal_and_pole_side(self):
        goal = Vec(5,0,0)
        for sign in (-1,1):
            points, normal, lengths = self.solve(
                self.root, goal, Vec(2,sign*4,0), self.initial)
            self.assertAlmostEqual((points[-1]-goal).length(), 0)
            self.assertGreater(points[1].xyz[1]*sign, 0)
            self.assertAlmostEqual((points[1]-points[0]).length(), 3)
            self.assertAlmostEqual((points[2]-points[1]).length(), 4)
            self.assertAlmostEqual((points[1]-self.root)*normal, 0)
            self.assertEqual(lengths, (3,4))

    def test_outer_and_inner_reach_limits(self):
        for distance, reach in ((20,7),(0.2,1)):
            points, _, _ = self.solve(self.root, Vec(distance,0,0),
                                       Vec(0,5,0), self.initial)
            self.assertAlmostEqual(points[-1].length(), reach)
            self.assertAlmostEqual((points[1]-points[0]).length(), 3)
            self.assertAlmostEqual((points[2]-points[1]).length(), 4)

    def test_collinear_pole_rejected(self):
        with self.assertRaisesRegex(ValueError, "Pole Vector"):
            self.solve(self.root, Vec(5,0,0), Vec(2,0,0), self.initial)


if __name__ == "__main__":
    unittest.main()
