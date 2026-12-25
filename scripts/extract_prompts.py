import ast, json, pathlib
root = pathlib.Path(r'C:\Users\yanwei\.dsh\im')
src = (root / 'inktime_src' / 'InkTime-main' / 'analyze_photos.py').read_text(encoding='utf-8')
tree = ast.parse(src)
out = {}
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name in ('call_vlm', 'generate_side_caption'):
        for sub in ast.walk(node):
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                name = sub.targets[0].id
                if name in ('system_prompt', 'user_text', 'user_prompt'):
                    out[f"{node.name}.{name}"] = ast.literal_eval(sub.value)
dest = root / 'InkPick' / 'data' / 'default_prompts.json'
dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
print('wrote', dest, 'keys=', sorted(out.keys()))
