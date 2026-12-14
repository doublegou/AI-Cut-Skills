"""Smoke fixture for Blender's background Cycles renderer."""
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
s = bpy.context.scene
s.world = bpy.data.worlds.new("Dark")
s.world.color = (0.002, 0.002, 0.002)
s.view_settings.view_transform = "Standard"
s.cycles.use_denoising = False
bpy.ops.object.camera_add(location=(0, 0, 5))
s.camera = bpy.context.object
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.83)
mat = bpy.data.materials.new("Signal")
mat.use_nodes = True
nodes = mat.node_tree.nodes
light = nodes.new("ShaderNodeEmission")
light.inputs[0].default_value = (0.95, 0.08, 0.015, 1)
mat.node_tree.links.new(light.outputs[0], nodes["Material Output"].inputs[0])
bpy.context.object.data.materials.append(mat)
