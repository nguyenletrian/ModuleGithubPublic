"""Regression: tiny-angle IK corrections must not collapse to identity."""
import ast
import math
from pathlib import Path
import unittest

STEP = Path(__file__).resolve().parents[1] / "UIs/RetargetSteps/Retarget_MatchChain.py"


class Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __mul__(self, other):
        if isinstance(other, Vec):
            return self.x*other.x + self.y*other.y + self.z*other.z
        return Vec(self.x*other, self.y*other, self.z*other)

    def __xor__(self, other):
        return Vec(self.y*other.z-self.z*other.y,
                   self.z*other.x-self.x*other.z,
                   self.x*other.y-self.y*other.x)

    def length(self):
        return math.sqrt(self*self)

    def normal(self):
        return self*(1/self.length())


class OM:
    MVector = Vec

    @staticmethod
    def MQuaternion(x=0, y=0, z=0, w=1):
        return x, y, z, w


def load_swing():
    tree = ast.parse(STEP.read_text(encoding="utf-8"))
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "_precise_swing")
    scope = {"om": OM, "math": math}
    exec(compile(ast.Module(body=[node], type_ignores=[]),
                 str(STEP), "exec"), scope)
    return scope["_precise_swing"]


class MatchChainPrecisionTests(unittest.TestCase):
    def setUp(self):
        self.swing = load_swing()

    def test_tiny_angles_are_preserved(self):
        for angle in (1e-3, 1e-4, 1e-6, 1e-9):
            x, y, z, w = self.swing(Vec(1,0,0),
                                    Vec(math.cos(angle), math.sin(angle), 0))
            self.assertAlmostEqual(x, 0)
            self.assertAlmostEqual(y, 0)
            self.assertAlmostEqual(2*math.atan2(z,w), angle, places=12)

    def test_parallel_and_opposite(self):
        self.assertEqual(self.swing(Vec(1,0,0), Vec(1,0,0)), (0,0,0,1))
        x, y, z, w = self.swing(Vec(1,0,0), Vec(-1,0,0))
        self.assertAlmostEqual(x, 0)
        self.assertAlmostEqual(y*y+z*z, 1)
        self.assertAlmostEqual(w, 0)


if __name__ == "__main__":
    unittest.main()
