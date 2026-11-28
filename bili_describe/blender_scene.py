"""Run only in a separate background Blender. Consumes data, never generated Python."""
import json
import math
import sys
from pathlib import Path


def main():
    import bpy
    spec_path, output = map(Path, sys.argv[sys.argv.index('--') + 1:])
    # The entry point validates data; validate again when the script is called directly.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from bili_describe.practice import validate_spec
    spec = validate_spec(json.loads(spec_path.read_text(encoding='utf-8-sig')))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    operators = {'cube': bpy.ops.mesh.primitive_cube_add, 'sphere': bpy.ops.mesh.primitive_uv_sphere_add,
                 'cylinder': bpy.ops.mesh.primitive_cylinder_add, 'plane': bpy.ops.mesh.primitive_plane_add,
                 'torus': bpy.ops.mesh.primitive_torus_add}
    for index, item in enumerate(spec['objects'], 1):
        operators[item['kind']](location=item['location'])
        obj = bpy.context.object
        obj.name = str(item.get('name', f'Practice_{index}'))
        obj.scale = item['scale']
        obj.rotation_euler = [math.radians(x) for x in item['rotation']]
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        if item.get('bevel'):
            modifier = obj.modifiers.new('Practice Bevel', 'BEVEL')
            modifier.width, modifier.segments = item['bevel'], 3
        material = bpy.data.materials.new(obj.name + '_Material')
        material.use_nodes = True
        bsdf = next(n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        bsdf.inputs['Base Color'].default_value = item['material']['color']
        bsdf.inputs['Roughness'].default_value = item['material']['roughness']
        obj.data.materials.append(material)
    text = bpy.data.texts.new('Practice_Readme')
    text.write('基础练习替代资产，不是原教程复杂资产的精确复刻。\n' + str(spec.get('description', '')))
    bpy.ops.wm.save_as_mainfile(filepath=str(output))
    report = {'blender_version': bpy.app.version_string, 'objects': [o.name for o in bpy.context.scene.objects],
              'note': '已创建基础场景；不代表原教程步骤已全部实践验证。'}
    output.with_suffix('.validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
