import os
import maya.cmds as cmds
import pymel.core as pm
from functools import partial
import maya.api.OpenMaya as om

import NLTA_General
for module in [NLTA_General]:
    try:
        importlib.reload(module)
    except:
        from importlib import reload
        reload(module)


curveTemplates = {
    "cube": [
        [-0.5,  0.5,  0.5], [ 0.5,  0.5,  0.5], [ 0.5,  0.5, -0.5], [-0.5,  0.5, -0.5], 
        [-0.5,  0.5,  0.5], [-0.5, -0.5,  0.5], [ 0.5, -0.5,  0.5], [ 0.5,  0.5,  0.5], 
        [ 0.5, -0.5,  0.5], [ 0.5, -0.5, -0.5], [ 0.5,  0.5, -0.5], [ 0.5, -0.5, -0.5], 
        [-0.5, -0.5, -0.5], [-0.5,  0.5, -0.5], [-0.5, -0.5, -0.5], [-0.5, -0.5,  0.5]
    ],
    
    "sphere": [
        [0.0, 1.0, 0.0], [0.0, 0.924, -0.383], [0.0, 0.707, -0.707], [0.0, 0.383, -0.924], 
        [0.0, 0.0, -1.0], [0.0, -0.383, -0.924], [0.0, -0.707, -0.707], [0.0, -0.924, -0.383], 
        [0.0, -1.0, 0.0], [0.0, -0.924, 0.383], [0.0, -0.707, 0.707], [0.0, -0.383, 0.924], 
        [0.0, 0.0, 1.0], [0.0, 0.383, 0.924], [0.0, 0.707, 0.707], [0.0, 0.924, 0.383], 
        [0.0, 1.0, 0.0], [-0.383, 0.924, 0.0], [-0.707, 0.707, 0.0], [-0.924, 0.383, 0.0], 
        [-1.0, 0.0, 0.0], [-0.924, -0.383, 0.0], [-0.707, -0.707, 0.0], [-0.383, -0.924, 0.0], 
        [0.0, -1.0, 0.0], [0.383, -0.924, 0.0], [0.707, -0.707, 0.0], [0.924, -0.383, 0.0], 
        [1.0, 0.0, 0.0], [0.924, 0.383, 0.0], [0.707, 0.707, 0.0], [0.383, 0.924, 0.0], 
        [0.0, 1.0, 0.0], [0.0, 0.924, 0.383], [0.0, 0.707, 0.707], [0.0, 0.383, 0.924], 
        [0.0, 0.0, 1.0], [-0.707, 0.0, 0.707], [-1.0, 0.0, 0.0], [-0.707, 0.0, -0.707], 
        [0.0, 0.0, -1.0], [0.707, 0.0, -0.707], [1.0, 0.0, 0.0], [0.707, 0.0, 0.707], 
        [0.0, 0.0, 1.0], [0.0, 0.0, -1.0], [0.707, 0.0, -0.707], [1.0, 0.0, 0.0], 
        [-1.0, 0.0, 0.0], [-0.924, 0.383, 0.0], [-0.707, 0.707, 0.0], [-0.383, 0.924, 0.0], 
        [0.0, 1.0, 0.0], [0.0, -1.0, 0.0]
    ],
    
    "diamond": [
        [0.0, 0.0, 0.866], [-0.866, 0.0, 0.0], [0.0, 0.0, -0.866], [0.866, 0.0, 0.0], 
        [0.0, 0.0, 0.866], [0.0, 1.0, 0.0], [-0.866, 0.0, 0.0], [0.0, -1.0, 0.0], 
        [0.866, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -0.866], [0.0, -1.0, 0.0], 
        [0.0, 0.0, 0.866]
    ],
    
    "locator": [
        [0.0, 0.0, 1.0], [0.0, 0.0, -1.0], [0.0, 0.0, 0.0], [-1.0, 0.0, 0.0], 
        [1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, -1.0, 0.0]
    ],
    
    "eye": [
        [-1.777, 0.0, 0.0], [-1.756, -0.135, 0.0], [-1.715, -0.406, 0.0], [-1.401, -0.706, 0.0], 
        [-1.013, -0.807, 0.0], [-0.546, -0.727, 0.0], [-0.473, -0.321, 0.0], [0.473, -0.321, 0.0], 
        [0.546, -0.727, 0.0], [1.013, -0.807, 0.0], [1.403, -0.706, 0.0], [1.705, -0.406, 0.0], 
        [1.812, 0.0, 0.0], [1.705, 0.406, 0.0], [1.403, 0.706, 0.0], [1.013, 0.807, 0.0], 
        [0.546, 0.727, 0.0], [0.473, 0.321, 0.0], [-0.473, 0.321, 0.0], [-0.546, 0.727, 0.0], 
        [-1.013, 0.807, 0.0], [-1.401, 0.706, 0.0], [-1.715, 0.406, 0.0], [-1.756, 0.135, 0.0], 
        [-1.777, 0.0, 0.0]
    ],
    
    "circle": [
        [0.784, 0.0, -0.784], [0.0, 0.0, -1.108], [-0.784, 0.0, -0.784], [-1.108, 0.0, 0.0], 
        [-0.784, 0.0, 0.784], [0.0, 0.0, 1.108], [0.784, 0.0, 0.784], [1.108, 0.0, 0.0]
    ],
    
    "circle_rotate": [
        [-0.703, 0.0, 0.229], [-0.641, 0.0, 0.466], [-0.49, 0.0, 0.675], [-0.269, 0.0, 0.827], 
        [0.0, 0.0, 0.87], [0.269, 0.0, 0.827], [0.511, 0.0, 0.704], [0.704, 0.0, 0.511], 
        [0.827, 0.0, 0.269], [0.867, 0.0, 0.073], [1.054, 0.0, 0.045], [0.703, 0.0, -0.229], 
        [0.641, 0.0, -0.466], [0.49, 0.0, -0.675], [0.269, 0.0, -0.827], [0.0, 0.0, -0.87], 
        [-0.269, 0.0, -0.827], [-0.511, 0.0, -0.704], [-0.704, 0.0, -0.511], [-0.827, 0.0, -0.269], 
        [-0.867, 0.0, -0.073], [-1.054, 0.0, -0.045], [-0.703, 0.0, 0.229], [-0.74, 0.0, 0.0], 
        [-0.703, 0.0, -0.229], [-0.598, 0.0, -0.435], [-0.435, 0.0, -0.598], [-0.229, 0.0, -0.703], 
        [0.0, 0.0, -0.74], [0.229, 0.0, -0.703], [0.434, 0.0, -0.598], [0.598, 0.0, -0.435], 
        [0.703, 0.0, -0.229], [0.74, 0.0, 0.0], [0.703, 0.0, 0.229], [0.598, 0.0, 0.435], 
        [0.435, 0.0, 0.598], [0.229, 0.0, 0.703], [0.0, 0.0, 0.74], [-0.229, 0.0, 0.703], 
        [-0.435, 0.0, 0.598], [-0.598, 0.0, 0.435], [-0.703, 0.0, 0.229]
    ],
    
    "circle_point_shoulder": [
        [0.0, 1.0, -5.0], [-0.309, 0.951, -5.0], [-0.588, 0.809, -5.0], [-0.809, 0.588, -5.0], 
        [-0.951, 0.309, -5.0], [-1.0, 0.0, -5.0], [-0.951, -0.309, -5.0], [-0.809, -0.588, -5.0], 
        [-0.588, -0.809, -5.0], [-0.309, -0.951, -5.0], [0.0, -1.0, -5.0], [0.309, -0.951, -5.0], 
        [0.588, -0.809, -5.0], [0.809, -0.588, -5.0], [0.951, -0.309, -5.0], [1.0, 0.0, -5.0], 
        [0.951, 0.309, -5.0], [0.809, 0.588, -5.0], [0.588, 0.809, -5.0], [0.309, 0.951, -5.0], 
        [0.0, 1.0, -5.0], [0.0, -1.0, -5.0], [0.0, 0.0, -5.0], [0.0, 0.0, 0.0]
    ],
    
    "circle_point_finger": [
        [0.0, 3.0, 0.0], [0.0, 3.134, 0.5], [0.0, 3.5, 0.866], [0.0, 4.0, 1.0], 
        [0.0, 4.5, 0.866], [0.0, 4.866, 0.5], [0.0, 5.0, 0.0], [0.0, 4.866, -0.5], 
        [0.0, 4.5, -0.866], [0.0, 4.0, -1.0], [0.0, 3.5, -0.866], [0.0, 3.134, -0.5], 
        [0.0, 3.0, 0.0], [0.0, 3.0, 0.0], [0.0, 3.0, 0.0], [0.0, 0.0, 0.0]
    ],
    
    "translate": [
        [-2.0, 4.0, 0.0], [-2.0, 2.0, 0.0], [-4.0, 2.0, 0.0], [-4.0, 3.0, 0.0], 
        [-6.0, 0.0, 0.0], [-4.0, -3.0, 0.0], [-4.0, -2.0, 0.0], [-2.0, -2.0, 0.0], 
        [-2.0, -4.0, 0.0], [-3.0, -4.0, 0.0], [0.0, -6.0, 0.0], [3.0, -4.0, 0.0], 
        [2.0, -4.0, 0.0], [2.0, -2.0, 0.0], [4.0, -2.0, 0.0], [4.0, -3.0, 0.0], 
        [6.0, 0.0, 0.0], [4.0, 3.0, 0.0], [4.0, 2.0, 0.0], [2.0, 2.0, 0.0], 
        [2.0, 4.0, 0.0], [3.0, 4.0, 0.0], [0.0, 6.0, 0.0], [-3.0, 4.0, 0.0], 
        [-2.0, 4.0, 0.0]
    ],
    
    "translate_forward_back": [
        [-4.0, 0.0, 0.0], [-2.0, 2.0, 0.0], [-2.0, 1.0, 0.0], [2.0, 1.0, 0.0], 
        [2.0, 2.0, 0.0], [4.0, 0.0, 0.0], [2.0, -2.0, 0.0], [2.0, -1.0, 0.0], 
        [-2.0, -1.0, 0.0], [-2.0, -2.0, 0.0], [-4.0, 0.0, 0.0]
    ],
    
    "rotate_point": [
        [0.0, 0.0, 0.0], [0.023, 1.306, 0.0], [0.231, 1.273, 0.0], [0.439, 1.167, 0.0], 
        [0.522, 1.084, 0.0], [0.464, 1.028, 0.0], [0.707, 1.076, 0.0], [0.771, 1.34, 0.0], 
        [0.698, 1.261, 0.0], [0.588, 1.372, 0.0], [0.309, 1.514, 0.0], [0.0, 1.561, 0.0], 
        [-0.309, 1.514, 0.0], [-0.588, 1.372, 0.0], [-0.698, 1.261, 0.0], [-0.771, 1.34, 0.0], 
        [-0.707, 1.076, 0.0], [-0.464, 1.028, 0.0], [-0.522, 1.084, 0.0], [-0.439, 1.167, 0.0], 
        [-0.231, 1.273, 0.0], [-0.023, 1.306, 0.0], [0.0, 0.0, 0.0]
    ],
    
    "switch_ik_fk": [
        [-0.841, -0.043, 0.0], [-0.806, 0.262, 0.0], [-0.688, 0.043, 0.0], [-0.661, 0.215, 0.0], 
        [-0.562, 0.408, 0.0], [-0.408, 0.562, 0.0], [-0.215, 0.661, 0.0], [0.0, 0.695, 0.0], 
        [0.215, 0.661, 0.0], [0.408, 0.562, 0.0], [0.562, 0.408, 0.0], [0.661, 0.215, 0.0], 
        [0.841, 0.043, 0.0], [0.806, -0.262, 0.0], [0.688, -0.043, 0.0], [0.661, -0.215, 0.0], 
        [0.562, -0.408, 0.0], [0.408, -0.562, 0.0], [0.215, -0.661, 0.0], [0.0, -0.695, 0.0], 
        [-0.215, -0.661, 0.0], [-0.408, -0.562, 0.0], [-0.562, -0.408, 0.0], [-0.661, -0.215, 0.0], 
        [-0.841, -0.043, 0.0], [-0.951, -0.309, 0.0], [-0.809, -0.588, 0.0], [-0.588, -0.809, 0.0], 
        [-0.309, -0.951, 0.0], [0.0, -1.0, 0.0], [0.309, -0.951, 0.0], [0.588, -0.809, 0.0], 
        [0.809, -0.588, 0.0], [0.951, -0.309, 0.0], [0.993, -0.043, 0.0], [0.806, -0.262, 0.0], 
        [0.841, 0.043, 0.0], [0.951, 0.309, 0.0], [0.809, 0.588, 0.0], [0.588, 0.809, 0.0], 
        [0.309, 0.951, 0.0], [0.0, 1.0, 0.0], [-0.309, 0.951, 0.0], [-0.588, 0.809, 0.0], 
        [-0.809, 0.588, 0.0], [-0.951, 0.309, 0.0], [-0.993, 0.043, 0.0], [-0.806, 0.262, 0.0]
    ],    
    "finger_diamon_part1": [
        [0.0, 0.0, 0.0], [0.0, 3.0, 0.0], [0.0, 4.0, 1.0], [0.0, 5.0, 0.0], 
        [0.0, 4.0, -1.0], [0.0, 3.0, 0.0], [-1.0, 4.0, 0.0], [0.0, 5.0, 0.0], 
        [1.0, 4.0, 0.0], [0.0, 3.0, 0.0], [-1.0, 4.0, 0.0], [0.0, 4.0, 1.0], 
        [1.0, 4.0, 0.0], [0.0, 4.0, -1.0], [-1.0, 4.0, 0.0]
    ],    
    "setting": [
        [0.258, 0.966, 0.0], [0.258, 1.166, 0.0], [-0.259, 1.166, 0.0], [-0.259, 0.966, 0.0], 
        [-0.22, 0.821, 0.0], [0.22, 0.821, 0.0], [0.258, 0.966, 0.0], [-0.259, 0.966, 0.0], 
        [-0.707, 0.707, 0.0], [-0.602, 0.601, 0.0], [-0.821, 0.22, 0.0], [-0.966, 0.258, 0.0], 
        [-1.139, 0.358, 0.0], [-0.881, 0.807, 0.0], [-0.707, 0.707, 0.0], [-0.966, 0.258, 0.0], 
        [-0.821, 0.22, 0.0], [-0.821, -0.22, 0.0], [-0.966, -0.259, 0.0], [-0.966, 0.258, 0.0], 
        [-0.966, -0.259, 0.0], [-1.139, -0.359, 0.0], [-0.88, -0.807, 0.0], [-0.707, -0.707, 0.0], 
        [-0.601, -0.602, 0.0], [-0.821, -0.22, 0.0], [-0.966, -0.259, 0.0], [-0.707, -0.707, 0.0], 
        [-0.258, -0.966, 0.0], [-0.22, -0.821, 0.0], [-0.601, -0.602, 0.0], [-0.22, -0.821, 0.0], 
        [0.22, -0.821, 0.0], [0.259, -0.966, 0.0], [0.259, -1.166, 0.0], [-0.258, -1.166, 0.0], 
        [-0.258, -0.966, 0.0], [0.259, -0.966, 0.0], [0.707, -0.707, 0.0], [0.602, -0.601, 0.0], 
        [0.22, -0.821, 0.0], [0.602, -0.601, 0.0], [0.821, -0.22, 0.0], [0.966, -0.258, 0.0], 
        [1.139, -0.358, 0.0], [0.881, -0.807, 0.0], [0.707, -0.707, 0.0], [0.966, -0.258, 0.0], 
        [0.966, 0.259, 0.0], [0.821, 0.22, 0.0], [0.821, -0.22, 0.0], [0.821, 0.22, 0.0], 
        [0.601, 0.602, 0.0], [0.707, 0.707, 0.0], [0.88, 0.807, 0.0], [1.139, 0.359, 0.0], 
        [0.966, 0.259, 0.0], [0.707, 0.707, 0.0], [0.258, 0.966, 0.0], [0.22, 0.821, 0.0], 
        [0.601, 0.602, 0.0], [0.22, 0.821, 0.0], [-0.22, 0.821, 0.0], [-0.602, 0.601, 0.0]
    ],
    
    "arc_half_rotate": [
        [0.0, 0.0, 0.917], [0.179, 0.0, 0.614], [0.232, 0.0, 0.714], [0.442, 0.0, 0.608], 
        [0.608, 0.0, 0.442], [0.714, 0.0, 0.232], [0.751, 0.0, 0.0], [0.714, 0.0, -0.232], 
        [0.608, 0.0, -0.442], [0.442, 0.0, -0.608], [0.232, 0.0, -0.714], [0.179, 0.0, -0.614], 
        [0.0, 0.0, -0.918], [0.308, 0.0, -1.06], [0.309, 0.0, -0.951], [0.588, 0.0, -0.809], 
        [0.809, 0.0, -0.588], [0.951, 0.0, -0.309], [1.0, 0.0, 0.0], [0.951, 0.0, 0.309], 
        [0.809, 0.0, 0.588], [0.588, 0.0, 0.809], [0.309, 0.0, 0.951], [0.308, 0.0, 1.06], 
        [0.0, 0.0, 0.917]
    ],
    
    "main_control": [
        [4.093, 0.0, -1.264], [3.698, 0.0, -1.201], [3.145, 0.0, -2.285], [2.285, 0.0, -3.145], 
        [1.201, 0.0, -3.698], [1.264, 0.0, -4.093], [1.758, 0.0, -4.014], [0.0, 0.0, -4.9], 
        [-1.758, 0.0, -4.014], [-1.264, 0.0, -4.093], [-1.201, 0.0, -3.698], [-2.285, 0.0, -3.145], 
        [-3.145, 0.0, -2.285], [-3.698, 0.0, -1.201], [-4.093, 0.0, -1.264], [-4.014, 0.0, -1.758], 
        [-4.9, 0.0, 0.0], [-4.014, 0.0, 1.758], [-4.093, 0.0, 1.264], [-3.698, 0.0, 1.201], 
        [-3.145, 0.0, 2.285], [-2.285, 0.0, 3.145], [-1.201, 0.0, 3.698], [-1.264, 0.0, 4.093], 
        [-1.758, 0.0, 4.014], [0.0, 0.0, 4.9], [1.758, 0.0, 4.014], [1.264, 0.0, 4.093], 
        [1.201, 0.0, 3.698], [2.285, 0.0, 3.145], [3.145, 0.0, 2.285], [3.698, 0.0, 1.201], 
        [4.093, 0.0, 1.264], [4.014, 0.0, 1.758], [4.9, 0.0, 0.0], [4.014, 0.0, -1.758], 
        [4.093, 0.0, -1.264], [3.698, 0.0, -1.201], [3.384, 0.0, -1.099], [3.558, 0.0, 0.0], 
        [3.384, 0.0, 1.099], [3.698, 0.0, 1.201], [3.384, 0.0, 1.099], [2.878, 0.0, 2.091], 
        [2.091, 0.0, 2.878], [1.099, 0.0, 3.384], [1.201, 0.0, 3.698], [1.099, 0.0, 3.384], 
        [0.0, 0.0, 3.558], [-1.099, 0.0, 3.384], [-1.201, 0.0, 3.698], [-1.099, 0.0, 3.384], 
        [-2.091, 0.0, 2.878], [-2.878, 0.0, 2.091], [-3.384, 0.0, 1.099], [-3.698, 0.0, 1.201], 
        [-3.384, 0.0, 1.099], [-3.558, 0.0, 0.0], [-3.384, 0.0, -1.099], [-3.698, 0.0, -1.201], 
        [-3.384, 0.0, -1.099], [-2.878, 0.0, -2.091], [-2.091, 0.0, -2.878], [-1.099, 0.0, -3.384], 
        [-1.201, 0.0, -3.698], [-1.099, 0.0, -3.384], [0.0, 0.0, -3.558], [1.099, 0.0, -3.384], 
        [1.201, 0.0, -3.698], [1.099, 0.0, -3.384], [2.091, 0.0, -2.878], [2.878, 0.0, -2.091], 
        [3.384, 0.0, -1.099]
    ],
    "quare":[
        [-2,0,2], [2,0,2], [2,0,-2], [-2,0,-2], [-2,0,2]
    ]
}



def IndexColorPick(data,*arr):
    colors_dict = {
        "Gray": (0, 0.17, 0.17, 0.17), "Black": (1, 0.0, 0.0, 0.0), "Dark Gray": (2, 0.25, 0.25, 0.25), "Light Gray": (3, 0.5, 0.5, 0.5),
        "Dark Red": (4, 0.61, 0.0, 0.0), "Dark Blue": (5, 0.0, 0.0, 0.3), "Blue": (6, 0.0, 0.0, 1.0), "Dark Green": (7, 0.0, 0.3, 0.0),
        "Dark purple": (8, 0.15, 0.0, 0.3), "Pink": (9, 0.9, 0.0, 0.9), "Brown": (10, 0.3, 0.1, 0.0), "Dark Brown": (11, 0.15, 0.05, 0.0),
        "Light Brown": (12, 0.66, 0.3, 0.1), "Red": (13, 1.0, 0.0, 0.0), "Light Green": (14, 0.0, 1.0, 0.0), "Dark Blue (Alt)": (15, 0.0, 0.0, 0.6),
        "White": (16, 1.0, 1.0, 1.0), "Yellow": (17, 1.0, 1.0, 0.0), "Cyan": (18, 0.0, 1.0, 1.0), "Jade": (19, 0.0, 1.0, 0.5),
        "Soft Pink": (20, 1.0, 0.71, 0.76), "Latte": (21, 0.9, 0.76, 0.5), "Light Yellow": (22, 1.0, 1.0, 0.6), "Middle Green": (23, 0.2, 0.8, 0.2),
        "Middle Brown": (24, 0.55, 0.27, 0.07), "Middle Yellow": (25, 1.0, 0.84, 0.0), "Little Green": (26, 0.6, 0.98, 0.6), "Little Jade": (27, 0.5, 1.0, 0.83),
        "Little Cyan": (28, 0.88, 1.0, 1.0), "Little Blue": (29, 0.69, 0.93, 0.93), "Little Purple": (30, 0.9, 0.9, 0.98), "Little Pink": (31, 1.0, 0.94, 0.96),
    }
    palette = cmds.palettePort(dimensions=(8,4),transparent=0,colorEditable=False,parent =data.get("parent"),height=data.get("height",100),width=data.get("width",100))
    for name, data in colors_dict.items():
        idx = data[0]
        r, g, b = data[1], data[2], data[3]
        cmds.palettePort(palette, edit=True, rgb=(idx, r, g, b))
    cmds.palettePort(palette, edit=True, cc=lambda: IndexColorChange(palette))
    return(palette)

def IndexColorChange(palette_name,*arr):
    color = cmds.palettePort(palette_name, query=True, scc=True)
    objs = cmds.ls(selection=True)        
    for obj in objs:
        objectType = cmds.objectType(obj)
        if objectType in ["transform","joint"]:
            shapes = cmds.listRelatives(obj,shapes=True,path=True)
            for shape in shapes:
                cmds.setAttr(shape+".overrideEnabled",True)
                cmds.setAttr(shape+".overrideColor",color)
        else:
            cmds.setAttr(obj+".overrideEnabled",True)
            cmds.setAttr(obj+".overrideColor",color)

def ShapePick(parentUI, *arr):
    palette = cmds.rowColumnLayout(adjustableColumn=True, parent=parentUI,nc=5)
    for name in curveTemplates.keys():
        cmds.button(
            label=name,
            command=lambda x, n=name: ShapeChange(n)
        )
    return palette

def ShapeASData(*arr):
    return(["Gear","SphereFourArrows","CircleFourArrows","CircleThreeArrows","CircleTwoArrows","CircleOneArrows","OneArrowThin",
    "OneArrow","TwoArrowsCurvedThin","TwoArrowsCurved","TwoArrowsThin","TwoArrow","FourArrowsCurvedThin","FourArrowsCurved",
    "FourArrowsThin","FourArrows","Locator","CrossThin","Cross","SphereDumbbell","SquareDumbbell","CircelDumbbell",
    "SpherePin","SquarePin","CirclePin","Diamond","Pyramid","Box","HalfSphere","Sphere","Triangle","Square",
    "HalfCircle","Circle"])


def ShapeData(*arr):
    return(curveTemplates)

def ShapeChangeSingle(data, *arr):
    shape = data["shape"]
    objs = data["objs"]
    if shape not in curveTemplates:
        cmds.warning("Shape not found: " + shape)
        return
    points = curveTemplates[shape]
    for obj in objs:
        if cmds.objExists(obj):
            if cmds.nodeType(obj) == "nurbsCurve":
                shape = obj
                transform = cmds.listRelatives(shape, p=True, f=True)[0]
            else:
                transform = obj
                shapes = cmds.listRelatives(transform,s=True,type="nurbsCurve",f=True) or []
                if not shapes:
                    cmds.warning("No curve shape found under: " + transform)
                    continue
                shape = shapes[0]

            if not cmds.objExists(shape):
                continue
            incoming = cmds.listConnections(shape,s=True,d=False,p=True,c=True) or []
            outgoing = cmds.listConnections(shape,s=False,d=True,p=True,c=True) or []
            cmds.delete(shape)

            new_curve = cmds.curve(d=1,p=points,name=transform.split("|")[-1] + "_crvTmp")
            new_shape = cmds.listRelatives(new_curve,s=True,f=True)[0]
            cmds.parent(new_shape,transform,shape=True,r=True)
            cmds.delete(new_curve)
            new_shape = cmds.listRelatives(transform,s=True,type="nurbsCurve",f=True)[-1]

            for i in range(0, len(incoming), 2):
                dst_attr = incoming[i]
                src_attr = incoming[i + 1]
                dst_attr = dst_attr.replace(shape,new_shape)
                try:
                    cmds.connectAttr(src_attr,dst_attr,f=True)
                except:
                    pass

            for i in range(0, len(outgoing), 2):
                src_attr = outgoing[i]
                dst_attr = outgoing[i + 1]
                src_attr = src_attr.replace(shape,new_shape)
                try:
                    cmds.connectAttr(src_attr,dst_attr,f=True)
                except:
                    pass
            cmds.rename(new_shape,shape.split("|")[-1])


def MirrorShape(*arr):
    sel = cmds.ls(sl=True)     
    sel01 = cmds.listRelatives(sel[0])
    sel02 = cmds.listRelatives(sel[1])     
    length = len(sel02)     
    for i in range(length):
        shape01 = cmds.ls(sel01[i] + ".cv[*]", fl=True)
        shape02 = cmds.ls(sel02[i] + ".cv[*]", fl=True)        
        y = 0               
        for a in shape02:
            ListXYZ = cmds.pointPosition(shape01[y], w=True)
            cmds.move(-ListXYZ[0], ListXYZ[1], ListXYZ[2], a, ws=True)
            y = y + 1

def CopyShape(*arr):
    selection = cmds.ls(selection=True, allPaths=True)
    if len(selection) > 1:
        shape_from = selection[0]
        shape_from_pivot = cmds.xform(shape_from, q=True, r=True, rp=True, ws=True)
        selection.remove(selection[0])
        shape_to = selection
        for i in shape_to:            
            object_pivot = cmds.xform(i, q=True, r=True, rp=True, ws=True)
            
            cmds.select(i + ".cv[*]")
            cluster_name = cmds.cluster()
            pivot_temp = cmds.xform(cluster_name, q=True, r=True, rp=True, ws=True)
            cmds.xform(i, a=True, rp=pivot_temp, ws=True)
            cmds.delete(cluster_name)
            
            copy = cmds.duplicate(shape_from, rr=True)[0]
            
            group_temp = cmds.group(em=True)
            contraint_temp = cmds.parentConstraint(i, group_temp, mo=False)
            cmds.matchTransform(copy, i, pos=True)
            cmds.parent(copy, group_temp)
            if cmds.listRelatives(copy, ad=True, type="transform", path=True):
                cmds.delete(cmds.listRelatives(copy, ad=True, type="transform", path=True))                
            try:
                cmds.makeIdentity(copy, apply=True, t=1, r=0, s=0, n=0)
            except (Exception):
                pass
                
            try:
                cmds.makeIdentity(copy, apply=True, t=0, r=1, s=0, n=0)
            except (Exception):
                pass
                
            try:
                cmds.makeIdentity(copy, apply=True, t=0, r=0, s=1, n=0)
            except (Exception):
                pass
                
            shape_new = cmds.listRelatives(copy, shapes=True, fullPath=True)
            for a in shape_new:
                array_connection = cmds.listConnections(a, plugs=True, connections=True)
                if array_connection:
                    b = 0
                    while (b < len(array_connection)):
                        cmds.disconnectAttr(array_connection[b], array_connection[b + 1])
                        b += 2

            old_shapes = cmds.listRelatives(i, shapes=True, fullPath=True) or []
            old_shape_names = [cmds.ls(s, sn=True)[0] for s in old_shapes]
            cmds.select(clear=True)
            cmds.select(shape_new, add=True)
            cmds.select(i, add=True)
            pm.mel.eval("parent -r -s")

            all_shapes = cmds.listRelatives(i, shapes=True, fullPath=True) or []
            shape_new_array = [s for s in all_shapes if s not in old_shapes]

            # Lưu các connection cần reconnect
            connsData = []
            attrsReconns = ['visibility']

            for attr in attrsReconns:
                if old_shapes:
                    src = cmds.connectionInfo(
                        old_shapes[0] + "." + attr,
                        sourceFromDestination=True
                    )
                    if src:
                        connsData.append([src, attr])

            # Xóa shape cũ
            for shape in old_shapes:
                cmds.lockNode(shape, lock=False)
                cmds.delete(shape)

            # Đổi tên shape mới thành tên shape cũ
            for new_shape, old_name in zip(shape_new_array, old_shape_names):
                cmds.rename(new_shape, old_name)

            # Lấy lại shape sau khi rename
            shape_new_array = cmds.listRelatives(i, shapes=True, fullPath=True) or []

            # Reconnect
            for src, attr in connsData:
                for shapeNew in shape_new_array:
                    cmds.connectAttr(src, shapeNew + "." + attr, force=True)
            
            cmds.xform(i, a=True, rp=object_pivot, ws=True)
            cmds.delete(group_temp)
            cmds.select(i)
    else:
        cmds.confirmDialog(title="Confirm", message="Please more than two shape", button=["Yes"], defaultButton="Yes", cancelButton="Yes")

def _curveShapes(ctrl):
    return [shape for shape in (cmds.listRelatives(
        ctrl, shapes=True, noIntermediate=True, type="nurbsCurve",
        fullPath=True) or []) if "Orig" not in shape.rsplit("|", 1)[-1]]


def _selectedCurveControls():
    """Return None for no selection; [] means selection without controllers."""
    selection = cmds.ls(selection=True, long=True) or []
    if not selection:
        return None
    controls = []
    for item in selection:
        node = item.split(".", 1)[0]
        nodeType = cmds.nodeType(node)
        if nodeType == "nurbsCurve":
            node = (cmds.listRelatives(node, parent=True, fullPath=True) or [None])[0]
        elif nodeType not in ("transform", "joint") and not cmds.objectType(
                node, isAType="transform"):
            continue
        if node:
            # Maya may return a short or partially qualified DAG name even
            # when the selection refers to a shape/component.
            paths = cmds.ls(node, long=True) or []
            if len(paths) == 1 and paths[0] not in controls:
                controls.append(paths[0])
    return controls


def _curveFn(shape):
    selection = om.MSelectionList()
    selection.add(shape)
    return om.MFnNurbsCurve(selection.getDagPath(0))


def _curveDisplay(node):
    data = {attr: cmds.getAttr(node + "." + attr) for attr in
            ("overrideEnabled", "overrideRGBColors", "visibility")}
    attrs = ("overrideColorR", "overrideColorG", "overrideColorB") if data[
        "overrideRGBColors"] else ("overrideColor",)
    for attr in attrs:
        data[attr] = cmds.getAttr(node + "." + attr)
    return data


def _applyCurveDisplay(node, data):
    for attr in ("overrideEnabled", "overrideRGBColors", "overrideColor",
                 "overrideColorR", "overrideColorG", "overrideColorB", "visibility"):
        plug = node + "." + attr
        if attr in data and cmds.objExists(plug) and cmds.getAttr(plug, settable=True):
            cmds.setAttr(plug, data[attr])


def QuickExportCurve(data, *arr):
    controls = _selectedCurveControls()
    if controls is None:
        controls = []
        for shape in cmds.ls(type="nurbsCurve", long=True) or []:
            parent = (cmds.listRelatives(shape, parent=True, fullPath=True) or [None])[0]
            if parent and parent not in controls:
                controls.append(parent)

    records = {}
    for ctrl in controls:
        shapes = _curveShapes(ctrl)
        if not shapes:
            continue
        record = _curveDisplay(ctrl)
        record["curveData"] = {}
        for shape in shapes:
            fn = _curveFn(shape)
            shapeData = _curveDisplay(shape)
            shapeData.update({
                "degree": fn.degree,
                "form": int(fn.form),
                "knots": [float(k) for k in fn.knots()],
                "pointData": {"controlPoints[{}]".format(i): [p.x, p.y, p.z]
                              for i, p in enumerate(fn.cvPositions(om.MSpace.kObject))},
            })
            record["curveData"][shape.rsplit("|", 1)[-1]] = shapeData
        records[ctrl] = record

    if not records:
        cmds.warning("ControlShape Export: no curve controllers in selection.")
        return
    filePath = os.path.join(data["sceneDataPath"], "dataCurveShape.json")
    NLTA_General.writeJsonFile(filePath, records)
    print("[ControlShape] Exported {} controllers: {}".format(len(records), filePath))
    return filePath


def _curvePoints(data):
    return [value for key, value in sorted(
        data.get("pointData", {}).items(),
        key=lambda item: int(item[0].rsplit("[", 1)[1].rstrip("]")))]


def _curveStructureMatches(shape, data):
    fn = _curveFn(shape)
    if (fn.numCVs != len(_curvePoints(data)) or fn.degree != data.get("degree")
            or int(fn.form) != data.get("form")):
        return False
    saved = data.get("knots")
    if saved is None:
        return True
    current = list(fn.knots())
    return len(current) == len(saved) and all(
        abs(a-b) <= 1e-8 for a, b in zip(current, saved))


def _curveConnections(shape, incoming):
    plugs = cmds.listConnections(shape, source=incoming, destination=not incoming,
                                plugs=True, connections=True) or []
    return [(plugs[i].split(".", 1)[1], plugs[i+1])
            for i in range(0, len(plugs), 2)]


def RebuildCurveShape(ctrl, curveChild, curveData, oldShape=None):
    """Create the exact saved curve; retain the old shape if reconnection fails."""
    points = _curvePoints(curveData)
    degree = int(curveData["degree"])
    form = int(curveData["form"])
    knots = curveData.get("knots")
    if len(points) < degree + 1 or not knots:
        raise RuntimeError("Curve rebuild requires saved CVs and knots: " + curveChild)
    if oldShape is None:
        candidate = ctrl + "|" + curveChild
        if cmds.objExists(candidate):
            oldShape = candidate

    incoming = _curveConnections(oldShape, True) if oldShape else []
    outgoing = _curveConnections(oldShape, False) if oldShape else []
    if any(attr == "create" for attr, plug in incoming):
        raise RuntimeError("Curve geometry is driven by an incoming connection: " + oldShape)

    temp = cmds.createNode("transform", name="NLTA_CurveImport#")
    newShape = None
    moved = []
    committed = False
    try:
        selection = om.MSelectionList()
        selection.add(temp)
        parent = selection.getDagPath(0).node()
        cvs = [om.MPoint(*point) for point in points]
        om.MFnNurbsCurve().create(cvs, list(knots), degree, form, False, False, parent)
        tempShape = cmds.listRelatives(temp, shapes=True, fullPath=True,
                                       type="nurbsCurve")[0]
        newShape = cmds.parent(tempShape, ctrl, shape=True, relative=True)[0]
        newShape = cmds.ls(newShape, long=True)[0]

        # Connect to the replacement before removing the original.
        for attr, other in incoming:
            cmds.connectAttr(other, newShape + "." + attr, force=True)
        for attr, other in outgoing:
            cmds.connectAttr(newShape + "." + attr, other, force=True)
            moved.append((attr, other))
        _applyCurveDisplay(newShape, curveData)
        if oldShape:
            cmds.delete(oldShape)
        committed = True
        newShape = cmds.rename(newShape, curveChild)
        return cmds.ls(newShape, long=True)[0]
    finally:
        if not committed and newShape:
            try:
                for attr, other in reversed(moved):
                    cmds.connectAttr(oldShape + "." + attr, other, force=True)
            finally:
                if cmds.objExists(newShape):
                    cmds.delete(newShape)
        if cmds.objExists(temp):
            cmds.delete(temp)


def _resolveCurveControl(saved):
    def transforms(name):
        return [node for node in (cmds.ls(name, long=True) or [])
                if cmds.objectType(node, isAType="transform")]
    exact = transforms(saved)
    if len(exact) == 1:
        return exact[0]
    leaf = saved.rsplit("|", 1)[-1]
    matches = transforms(leaf)
    return matches[0] if len(matches) == 1 else None


def _selectedCurveRecord(ctrl, data):
    """Resolve saved data from the selected control, not the other way around."""
    if ctrl in data:
        return ctrl
    leaf = ctrl.rsplit("|", 1)[-1]
    candidates = [name for name in data if name.rsplit("|", 1)[-1] == leaf]
    # A saved short/partial path can already identify this exact DAG node.
    exact = [name for name in candidates if ctrl in (
        cmds.ls(name, long=True) or []) and len(cmds.ls(name, long=True) or []) == 1]
    if len(exact) == 1:
        return exact[0]
    if len(candidates) == 1:
        saved = candidates[0]
        live = cmds.ls(saved, long=True) or []
        # An old path may no longer exist after AS rebuild. Never steal data
        # from an existing different controller with the same short name.
        if not live or ctrl in live:
            return saved
    return None


def _matchCurveShapes(ctrl, saved):
    """Prefer exact names; only pair an unambiguous renamed shape."""
    existing = {shape.rsplit("|", 1)[-1]: shape for shape in _curveShapes(ctrl)}
    pairs = {name: existing.pop(name) for name in saved if name in existing}
    remaining = [name for name in saved if name not in pairs]
    # Resolve structurally identical candidates only when unique on both sides.
    for name in list(remaining):
        candidates = [key for key, path in existing.items()
                      if _curveStructureMatches(path, saved[name])]
        if len(candidates) != 1:
            continue
        key = candidates[0]
        if sum(_curveStructureMatches(existing[key], saved[n]) for n in remaining) != 1:
            continue
        pairs[name] = existing.pop(key)
        remaining.remove(name)
    if len(remaining) == 1 and len(existing) == 1:
        pairs[remaining.pop()] = existing.popitem()[1]
    if existing and remaining:
        cmds.warning("ControlShape: ambiguous renamed shapes on " + ctrl +
                     "; unmatched shapes were left unchanged.")
        remaining = []
    for name in remaining:
        pairs[name] = None
    return pairs


def _importCurveData(filePath):
    if not os.path.isfile(filePath):
        cmds.warning("ControlShape data not found: " + filePath)
        return 0
    data = NLTA_General.readJsonFile(filePath)
    if not isinstance(data, dict) or not data:
        cmds.warning("ControlShape: no saved curve data in " + filePath)
        return 0

    selected = _selectedCurveControls()
    resolved = {}
    if selected is None:
        for saved, record in data.items():
            ctrl = _resolveCurveControl(saved)
            if ctrl:
                resolved.setdefault(ctrl, []).append((saved, record))
    else:
        for ctrl in selected:
            saved = _selectedCurveRecord(ctrl, data)
            if saved is None:
                cmds.warning("ControlShape: no matching saved data for " + ctrl)
                continue
            resolved[ctrl] = [(saved, data[saved])]
        print("[ControlShape] Selected {} controller(s), matched {}.".format(
            len(selected), len(resolved)))
        if not resolved:
            cmds.warning("ControlShape: no selected controller matched " + filePath)
            return 0

    count = 0
    originalSelection = cmds.ls(selection=True, long=True) or []
    try:
        for ctrl, records in resolved.items():
            if len(records) != 1:
                cmds.warning("ControlShape: multiple saved controllers match " + ctrl)
                continue
            record = records[0][1]
            shapes = record.get("curveData", {})
            if not shapes:
                continue
            _applyCurveDisplay(ctrl, record)
            for name, oldShape in _matchCurveShapes(ctrl, shapes).items():
                shapeData = shapes[name]
                try:
                    if oldShape and _curveStructureMatches(oldShape, shapeData):
                        for i, position in enumerate(_curvePoints(shapeData)):
                            cmds.xform(oldShape + ".cv[{}]".format(i),
                                       objectSpace=True, translation=position)
                        _applyCurveDisplay(oldShape, shapeData)
                    else:
                        # Keep the live rig's renamed shape name when replacing it.
                        targetName = oldShape.rsplit("|", 1)[-1] if oldShape else name
                        print("[ControlShape] Rebuilding: " + ctrl + "|" + targetName)
                        RebuildCurveShape(ctrl, targetName, shapeData, oldShape)
                    count += 1
                except (RuntimeError, ValueError, TypeError, KeyError) as exc:
                    cmds.warning("ControlShape skipped {}|{}: {}".format(ctrl, name, exc))
    finally:
        if originalSelection:
            cmds.select(originalSelection, replace=True)
        else:
            cmds.select(clear=True)
    print("[ControlShape] Imported {} shapes from {}".format(count, filePath))
    return count


def QuickImportCurve(data, *arr):
    return _importCurveData(os.path.join(data["sceneDataPath"], "dataCurveShape.json"))


def ImportCurveFromFile(*arr):
    result = cmds.fileDialog2(fileMode=1, caption="Select Curve Shape JSON",
                              fileFilter="JSON Files (*.json)")
    if result:
        return _importCurveData(result[0])
