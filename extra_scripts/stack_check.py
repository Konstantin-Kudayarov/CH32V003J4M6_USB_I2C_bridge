Import("env")
import glob
import os
import re
import subprocess

MAX_FUNC_STACK = 256      # Максимум байт стека на одну функцию/метод
MAX_RAM_PLUS_STACK = 1700 # Порог (статическая RAM + макс. кадр стека) из 2048 Б

def get_tool(env, tool_suffix):
    cc = env.subst("$CC")
    if cc.endswith("gcc"):
        return cc[:-3] + tool_suffix
    return env.subst(f"${tool_suffix.upper()}")

def normalize_cpp_name(sig):
    # Отрезаем параметры (...) и константность/квалификаторы после них
    before_args = sig.split("(", 1)[0].strip()
    # Если это оператор (например, "int MyClass::operator<<(int)"), сохраняем "MyClass::operator<<"
    op_match = re.search(r'([\w:<>~]+\s*::\s*operator\S*|operator\S*)$', before_args)
    if op_match:
        return op_match.group(1).replace(" ", "")
    # Иначе убираем возвращаемый тип (всё до последнего пробела вне угловых скобок <...>)
    depth = 0
    last_space = -1
    for i, ch in enumerate(before_args):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        elif ch == " " and depth == 0:
            last_space = i
    return before_args[last_space + 1:].lstrip("*&")

def check_stack_on_elf(source, target, env):
    build_dir = env.subst("$BUILD_DIR")
    elf_path = str(target[0])
    nm_tool = get_tool(env, "nm")
    size_tool = get_tool(env, "size")

    # 1. Реальные функции и методы в итоговом firmware.elf
    nm_out = subprocess.check_output([nm_tool, "--defined-only", "-C", elf_path], text=True)
    elf_funcs = set()
    for line in nm_out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] in ("T", "t", "W", "w"):
            elf_funcs.add(normalize_cpp_name(parts[2]))

    # 2. Сопоставляем с .su файлами
    su_files = glob.glob(os.path.join(build_dir, "**", "*.su"), recursive=True)
    active_funcs = []

    for path in su_files:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.strip().split("\t")
                if len(parts) >= 3:
                    raw_sig = parts[0].split(":", 3)[-1]
                    func_name = normalize_cpp_name(raw_sig)
                    size = int(parts[1])
                    kind = parts[2]
                    if func_name in elf_funcs:
                        active_funcs.append((size, kind, raw_sig))

    active_funcs = sorted(set(active_funcs), reverse=True)

    # 3. Статическая RAM (.data + .bss)
    size_out = subprocess.check_output([size_tool, elf_path], text=True).splitlines()
    static_ram = 0
    if len(size_out) >= 2:
        cols = size_out[1].split()
        static_ram = int(cols[1]) + int(cols[2])

    print("\n=== ACTIVE FIRMWARE STACK REPORT ===")
    for size, kind, sig in active_funcs[:10]:
        tag = f" [{kind}]" if kind != "static" else ""
        print(f"  {size:4d} B | {sig}{tag}")

    max_frame = active_funcs[0][0] if active_funcs else 0
    print(f"Static RAM: {static_ram} B | Max single frame: {max_frame} B | Free margin: {2048 - static_ram - max_frame} B")
    print("===================================\n")

    # 4. Остановка сборки при превышении лимитов
    errors = []
    for size, kind, sig in active_funcs:
        if "dynamic" in kind:
            errors.append(f"Dynamic/unbounded stack in '{sig}' ({size} B)")
        if size > MAX_FUNC_STACK:
            errors.append(f"Function '{sig}' uses {size} B stack (limit {MAX_FUNC_STACK} B)")

    if static_ram + max_frame > MAX_RAM_PLUS_STACK:
        errors.append(f"Total RAM+Stack ({static_ram + max_frame} B) exceeds safe limit ({MAX_RAM_PLUS_STACK} B)")

    if errors:
        for err in errors:
            print(f"*** STACK CHECK ERROR: {err} ***")
        env.Exit(1)

env.AddPostAction("$BUILD_DIR/${PROGNAME}.elf", check_stack_on_elf)