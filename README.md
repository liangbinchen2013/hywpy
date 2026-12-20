# hywpy

hywpy 是把 **g++ 与 Python 缝合在一起**的混合编程工具链：在 `.hywpy` 文件里同时编写 Python 宿主代码和 C++ 嵌入代码（或反过来，用 C++ 宿主代码嵌入 Python），hywpy 自动生成 pybind11 绑定或嵌入入口、调用 g++ 编译，并在编译期完成类型校验、`$变量` 插值与源码行号映射。

- 不修改 g++ / CPython
- Python 调用 C++：`cpp '''...'''` 块自动导出为 Python 函数
- C++ 调用 Python：`python '''...'''` 块通过 `pybind11::embed` 嵌入，使用 `py::call()` 调用；v0.2 起还可以在 C++ 代码里直接写 Python `def`，编译期自动转译为嵌入脚本与 C++ 包装函数
- 纯 Python `.py` 与纯 C++ `.cpp` 源文件同样可以直接 `check` / `build` / `run`
- 详细的 rustc 风格中文诊断（错误码、文件行列、源码片段、插入符、修复提示）
- 可通过 PyInstaller 打包为单文件独立可执行程序 `hywpy.exe`

> 当前版本 `0.2.0` 已支持 Python 宿主、C++ 宿主（含内联 Python `def` 转译）、纯 Python 与纯 C++ 模式，并附带 `hywpy.exe` 打包脚本。
> 仍在路线图中的特性见文末，完整设计见 [docs/technical-design.md](docs/technical-design.md)。

## 环境要求

- Python 3.10+
- g++（支持 C++17，能编译 Python 扩展；Windows 推荐 MSYS2 UCRT64 g++ 搭配官方 MSVC Python）
- Git（开发）

## 安装

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

开发依赖包含 `pytest`、`pytest-cov`、`ruff`、`build`、`pyinstaller`；运行依赖为 `lark`、`pybind11`、`jinja2`、`tomli`（Python < 3.11）。

## 快速开始

```bash
hywpy new demo
cd demo
hywpy run main.hywpy
```

输出：

```text
7
[5, 4, 3, 1, 1]
```

`hywpy new` 会生成：

```text
demo/
├── .hyproj
├── main.hywpy
└── include/
```

## 混合源码 `.hywpy`

`.hywpy` 的默认宿主是 Python（可用 `--host cpp` 或 `.hyproj` 的 `host = "cpp"` 切换为 C++ 宿主）。

### Python 宿主调用 C++

在 Python 宿主代码中用 `cpp '''...'''`（或 `cpp """..."""`）嵌入 C++，块内顶层函数会被自动校验并导出为 Python 函数：

```python
# main.hywpy
import math

cpp '''
#include <algorithm>
#include <functional>
#include <vector>

std::vector<int> sort_desc(std::vector<int> values) {
    std::sort(values.begin(), values.end(), std::greater<int>());
    return values;
}

int add(int a, int b) { return a + b; }
'''

data = [3, 1, 4, 1, 5]
print(add(3, 4))        # 7
print(sort_desc(data))  # [5, 4, 3, 1, 1]
```

嵌入块由 Lark 按行首的 `cpp '''` 起始，以成对的 `'''` / `"""` 结束；支持多行代码与缩进块。

### 类型编组

函数参数与返回值必须可跨语言转换，否则报 `E4001` 并定位到原始 `.hywpy` 行列：

| C++ 类型 | Python 类型 |
|---|---|
| `int` / `long` / `long long` 等整数类型 | `int` |
| `float` / `double` | `float` |
| `bool` | `bool` |
| `std::string` | `str` |
| `std::vector<T>` | `list` |
| `std::map<K, V>`（键为整数、`bool` 或 `std::string`） | `dict` |
| `std::tuple<...>` | `tuple` |
| `std::optional<T>` | `T \| None` |

- 参数支持按值以及 `const T` / `const T&`；返回值支持按值或 `void`。
- 指针、非 const 引用、右值引用、自定义类（v0.2）等会被拒绝，并提示手动编写 pybind11 绑定。
- `main` 函数不会导出；同名函数重复导出（含重载）与默认参数会报 `E4003`，需重命名或手写绑定。
- 当前 C++ 块中只有顶层函数声明会生成绑定，`namespace` 内的函数也可识别并限定导出。

### 编译期 `$var` 插值

宿主代码顶层的字面量赋值（`int` / `float` / `str` / `bool`）可在 C++ 块中用 `$变量名` 引用，编译期完成替换：

```python
N = 10
RATE = 2.5
NAME = "hywpy"

cpp '''
int scale(int x) { return x * $N; }
double rate() { return $RATE; }
const char* name() { return $NAME; }
'''

print(scale(5))  # 50
print(rate())    # 2.5
print(name())    # hywpy
```

- 字符串会转义为 C++ 双引号字面量，`bool` 生成 `true` / `false`。
- 变量未在宿主顶层声明 → `E2001`；已声明但不是字面量（例如函数调用结果）→ `E2002`。
- 插值是文本替换，请放在表达式位置使用（例如 `return $NAME;`，不要写成 `"$NAME"`）。

### C++ 宿主调用 Python

用 `--host cpp`（或 `.hyproj` 中 `host = "cpp"`）将 `.hywpy` 按 C++ 宿主解析。宿主代码中用 `python '''...'''` 嵌入 Python 代码块，整个 C++ 程序会通过 `pybind11::embed` 链接 Python 并编译为可执行文件：

```cpp
// app.hywpy（hywpy run --host cpp app.hywpy）
#include <iostream>
#include <string>
#include <vector>

const int N = 10;

python '''
def process(data):
    return sorted(data, reverse=True)

def scale(x):
    return x * $N
'''

int main(int argc, char** argv) {
    py::call("process", std::vector<int>{3, 1, 4, 1, 5});
    for (int x : py::call("process", std::vector<int>{3, 1, 4, 1, 5})) {
        std::cout << x << " ";
    }
    std::cout << std::endl;
    std::cout << py::call("scale", 5).cast<int>() << std::endl;
    return 0;
}
```

- 所有 `python` 块会在解释器启动后按顺序执行到 `__main__` 命名空间；宿主代码必须定义 `main()`，hywpy 会将其重命名为包装入口并在初始化解释器后调用（支持 `main()`、`main(argc)`、`main(argc, argv)`）。
- `py::call("name", args...)` 调用嵌入的 Python 函数，返回可迭代的 `CallResult`：可直接范围 `for`，也可 `.cast<T>()` 转为 C++ 类型（需要 `#include <pybind11/stl.h>` 支持的标准容器转换由生成源码自动包含）。
- Python 抛出的异常会打印到 stderr 并以退出码 `1` 结束。
- C++ 宿主中的 `$var` 来自 C++ 顶层字面量声明（如 `const int N = 10;`、`constexpr double RATE = 2.5;`、`const std::string NAME = "hywpy";`），在 `python` 块中转换为 Python 字面量；未声明 → `E2001`，非字面量 → `E2002`。

#### 内联 Python `def`（v0.2 转译写法）

v0.2 起可以直接在 C++ 宿主代码（例如 `main` 函数体内）写缩进的 Python `def`，无需 `python '''...'''` 包裹：

```cpp
// inline.hywpy  →  hywpy run --host cpp inline.hywpy
#include <iostream>

int main() {
    def add(a, b):            // ← Python 的 def，编译期被转译
        return a + b
    std::cout << add(3, 5);
    return 0;
}
```

输出 `8`。实现方式与规则：

- **转译流程**：hywpy 在编译期扫描 C++ 宿主代码，把每个 `def 名称(...):` 行以及相对它更深入缩进的函数体抽出来、按缩进去除公共前缀后写入嵌入的 Python 脚本；原位置用等量空行替代，保持后续代码与错误诊断的行号不变。内联 `def` 与显式 `python '''...'''` 块按源码行号顺序执行。
- **自动生成包装函数**：为每个内联 `def` 在全局作用域生成 `template <typename... Args> inline hywpy_bridge::CallResult 名称(Args&&... args)`，内部调用 `pybind11::call("名称", ...)`。因此 C++ 里可以直接写 `add(3, 5)`，不需要再手写 `py::call("add", 3, 5)`。
- **结果用法**：`CallResult` 支持 `std::cout << add(3, 5)`（配合 `operator<<` 输出 Python 结果的字符串形式）、`int x = add(3, 5);`（隐式转换）、`add(3, 5).cast<int>()`、作为另一个内联函数的参数嵌套调用（`mul(add(1, 2), 4)` 输出 `12`），以及 `for (int x : ...)` 范围遍历。
- **语法细节**：`def` 行尾可以带 C++ `//` 注释（会被剥离）；函数体必须比 `def` 行缩进更深；支持单行套件 `def f(x): return x + 1`，也支持 `def f(x):  # 说明` 后接缩进函数体。无法构成合法 `def ...:` 的文本（注释、字符串、预处理行里的 `def`）不会被误识别。
- **命名限制**：与 C++ 保留字冲突的名字（如 `int`、`main`）不会生成包装函数；同名内联 `def` 只生成一个包装函数。
- **校验**：内联 `def` 会被提取为 Python 代码做语法检查，出错报 `E1002` 并把行列映射回 `.hywpy`/`.cpp` 原始位置；`hywpy check` 还会对生成的完整 C++ 源码执行 `g++ -fsyntax-only`，所以 C++ 语法错误（例如缺少分号、未声明变量）也会在 `check` 阶段报 `E5001`。
- **当前限制**：内联 `def` 暂不支持 `$var` 插值（需要插值时请使用显式 `python '''...'''` 块）；内联函数体按 C++ 宿主源码扫描，不适用于 Python 宿主。

### 纯 Python 与纯 C++

- `.py`：直接执行原文件；`check` 做语法检查，`build` 输出带恒等源码映射的 `main.py` 与 `main.py.map`。
- `.cpp`：不嵌入 Python 时按纯 C++ 直接调用 g++ 编译；`check` 使用 `g++ -fsyntax-only`（不产生产物），`build` 生成可执行文件，`run` 编译后执行并转发参数与退出码。`[cpp]` 的 `flags` / `includes` / `standard` / `compiler` 同样生效。如果 `.cpp` 中包含内联 Python `def` 或 `python '''...'''` 块，会自动按 C++ 宿主混合模式处理（`check` / `build` / `run` 均适用）。

## CLI 用法

```bash
hywpy --version
hywpy info
hywpy new <name>
hywpy check <file> [--host cpp|python|mixed]
hywpy build <file> [-o <dir>] [--host cpp|python|mixed]
hywpy run [--host cpp|python|mixed] <file> [args...]
```

| 命令 | 行为 |
|---|---|
| `hywpy new <name>` | 创建项目骨架（`.hyproj`、`main.hywpy`、`include/`） |
| `hywpy check <file>` | 解析、插值、类型校验、Python 语法检查（含内联 `def`）；C++ 宿主还会对生成的 C++ 执行 `g++ -fsyntax-only`；纯 C++ 同样调用 `g++ -fsyntax-only`；不写任何产物 |
| `hywpy build <file>` | Python 宿主：生成 `main.py`、`main.py.map`、`_hywpy_ext.cpp` 并编译扩展；C++ 宿主/纯 C++：编译可执行文件。默认输出到 `build/<文件名>/`，`-o` 可覆盖 |
| `hywpy run <file>` | 构建后立即执行入口（Python 宿主用 Python 运行 `main.py`，C++ 宿主/纯 C++ 直接运行可执行文件）；默认产物在 `.hywpycache/build/<文件名>/`，`args...` 原样传给程序 |
| `hywpy info` | 显示 hywpy / Python / 平台信息 |

补充：

- `--host` 优先级：命令行 `--host` > `.hyproj` 的 `mode` / `host` > 文件扩展名（`.cpp` → cpp，`.py` → python，`.hywpy` → 混合模式，默认宿主 python）。
- C++ 宿主写法：`hywpy run --host cpp app.hywpy`，或在 `.hyproj` 中设置 `mode = "mixed"`、`host = "cpp"` 后直接 `hywpy run app.hywpy`。含内联 Python `def` 或 `python '''...'''` 块的 `.cpp` 会自动识别为 C++ 宿主混合模式，无需 `--host`。
- 构建成功后可进入产物目录运行 `python main.py`（确保扩展与 `main.py` 同目录），或直接运行生成的可执行文件。
- 冻结版 `hywpy.exe` 内部使用隐藏的 `_python` 子命令运行生成的 Python 入口，复用打包进去的解释器与已加载的 `_hywpy_ext` 扩展。

### 独立可执行文件 `hywpy.exe`（v0.2）

在已安装开发依赖的虚拟环境中执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

产物为 `dist\hywpy.exe`（PyInstaller 单文件控制台程序，当前环境约 12 MB）。脚本以 `packaging/hywpy_entry.py` 为入口，并打包：

- `hywpy` 包内数据：Lark 语法 `grammar.lark`、全部 Jinja2 模板；
- `pybind11` 头文件、`lark` 子模块；
- 当前 Python 的 `Include/` 头文件、`libs/python313.lib` 与 `libs/python3.lib`（用于在冻结环境里继续通过 g++ 编译 pybind11 扩展与嵌入可执行程序）。

使用方式：把 `hywpy.exe` 复制到任意目录，直接执行 `hywpy.exe new demo`、`hywpy.exe run demo\main.hywpy`、`hywpy.exe run --host cpp app.hywpy` 等，无需安装 hywpy 或其 Python 依赖。运行时注意：

- 仍需系统 PATH 中有 `g++`（用于编译 C++ 扩展、C++ 宿主及纯 C++ 程序）。
- Python 宿主混合项目（`cpp '''...'''`）与纯 Python 由内置解释器运行，无需额外安装 Python。
- C++ 宿主生成的可执行文件通过 `python313.dll` 嵌入 Python，运行这类可执行文件以及链接系统 Python 时仍要求本机安装 Python 3.13（`python313.dll` 在 PATH 中，标准库可用）。
- 打包版本与构建时的 Python ABI 绑定（此处为 CPython 3.13 64 位，扩展后缀 `.cp313-win_amd64.pyd`）；更换 Python 版本后请重新运行打包脚本。

### 缓存

`build` 与 `run` 会按「源文件内容 + 有效 `.hyproj` 配置 + hywpy 版本 + Python 扩展后缀 + 模块名」计算内容哈希，把产物缓存到项目根目录的 `.hywpycache/<hash>/`。命中缓存时直接恢复产物并跳过 g++ 编译；源码或配置变化会自动生成新缓存条目。缓存目录已加入 `.gitignore`。

### 源码映射

生成的 `main.py` 尽量保持宿主代码原始行号：第一个 C++ 块被替换为 `from _hywpy_ext import <导出函数...>` 及等量空行，其余块替换为等量空行，因此 Python 代码里的 traceback 行号与 `.hywpy` 原文一致。`main.py.map` 记录每一生成行对应的原始行号：

```json
{
  "version": 1,
  "source": "main.hywpy",
  "lines": [1, 2, 3, 4, 5, 6, 7]
}
```

## 项目配置 `.hyproj`

查找规则：从源文件所在目录向上逐级查找 `.hyproj`。示例：

```toml
[project]
name = "demo"
mode = "mixed"          # cpp | python | mixed
host = "python"         # mixed 模式下的入口宿主

[cpp]
standard = "c++17"
compiler = "g++"
flags = ["-O2", "-Wall"]
includes = ["./include"]

[python]
version = ">=3.10"
packages = []

[bridge]
exceptions = "propagate"   # propagate | wrap
gil = "auto"               # auto | manual
```

- `[cpp].flags` 会传给 g++；`[cpp].includes` 的相对路径相对于 `.hyproj` 所在目录解析。
- 未知配置项、类型错误、非法取值会报 `E3003`；配置无法读取或 TOML 语法错误报 `E3002`。
- `[python]` 与 `[bridge]` 字段已可解析，其中 `[bridge]` 的异常/GIL 策略将在后续版本接入生成代码。

## 错误诊断

错误输出到 stderr，采用 rustc 风格：

```text
error[E4001]: 不支持的跨语言类型 'int*'（函数 'get' 的返回类型）: 指针无法自动转换
  --> main.hywpy:2:1
   |
 2 | int* get() { return nullptr; }
   | ^^^^
   |
   = 提示: 指针需要在 pybind11 中手动编写绑定（例如 return_value_policy::reference）
```

| 错误码 | 含义 |
|---|---|
| `E1001` | 未预期的字符 / token（Lark 解析失败、嵌入块缺少结束符） |
| `E1002` | Python 宿主 / 嵌入 Python 块 / 内联 Python `def` 语法错误（行列映射回原文） |
| `E2001` | 未声明的 `$变量` 插值 |
| `E2002` | `$变量` 不是字面量，无法在编译期确定值 |
| `E3001` | 源文件不存在或无法读取 |
| `E3002` | 配置文件不存在 / 无法解析 |
| `E3003` | 配置项非法或取值无效 |
| `E3004` | 无法根据扩展名判断宿主语言 |
| `E3005` | 不支持的运行模式，或程序无法启动 / 产物写入失败 |
| `E3006` | 项目骨架目录已存在或无法创建 |
| `E4001` | 不支持的跨语言类型（指针、引用、自定义类型等） |
| `E4003` | 重复导出函数名 / 不支持重载自动绑定 / 默认参数 |
| `E5001` | g++ 编译失败（Python 宿主绑定、C++ 宿主嵌入、纯 C++ 均适用） |
| `E5002` | 找不到或无法启动 C++ 编译器 |

示例：验证错误不会生成任何产物：

```bash
hywpy check main.hywpy
hywpy run main.hywpy
```

## 运行时兼容层

`hywpy.runtime` 提供 C++ 风格的 I/O 兼容层，当前可供 Python 代码直接使用：

```python
from hywpy.runtime import cin, cout, endl, flush

cout << "hello" << " " << 42 << endl
name = cin.read_token()
age = cin.read_int()
```

- `cout << x` 支持链式输出，`bool` 按 C++ 默认格式输出为 `1` / `0`；`endl`、`ends`、`flush` 可作为流操纵符。
- `cin` 按空白分词，提供 `read_token()`、`read_tokens(n)`、`read_int()`、`read_float()`、`read_bool()`；EOF 抛 `EOFError`，解析失败抛 `ValueError`。
- 原生 C++ 宿主直接使用标准 `std::cin` / `std::cout`；在 C++ 宿主中把 `cin >> x` / `cout << x` 风格转译到 Python 桥接仍在路线图中。
- `hywpy.runtime.io` 已为 Python 侧桥接准备好输入输出基础实现。

## 项目结构

```text
hywpy/
├── pyproject.toml              # hatchling 打包、依赖、ruff / pytest 配置
├── README.md
├── docs/
│   └── technical-design.md     # 技术设计文档（v0.2 草案）
├── src/hywpy/
│   ├── __init__.py             # 版本号（动态读取）
│   ├── __main__.py             # python -m hywpy 入口
│   ├── cli.py                  # new / check / build / run / info
│   ├── builder.py              # check / build 流程编排、语法映射
│   ├── codegen.py              # 生成 Python 入口与 source map
│   ├── cache.py                # 内容哈希缓存（.hywpycache）
│   ├── config.py               # .hyproj 解析与宿主语言解析
│   ├── errors.py               # 错误码与 rustc 风格诊断格式化
│   ├── frontend/
│   │   ├── grammar.lark        # Lark 语法（单一事实来源）
│   │   ├── parser.py           # 解析为 Module / HostCode / EmbedBlock
│   │   ├── splitter.py         # 按语言拆分宿主片段与嵌入块
│   │   ├── ast_nodes.py        # AST 节点
│   │   ├── inline_python.py    # 提取 C++ 宿主中的内联 Python def（v0.2）
│   │   └── interpolation.py    # $var 编译期插值
│   ├── bridge/
│   │   ├── marshalling.py      # 类型编组规则与校验
│   │   ├── cpp_scan.py         # 顶层 C++ 函数签名扫描
│   │   ├── binding_gen.py      # 生成 pybind11 模块源码（Python→C++）
│   │   └── embed_gen.py        # 生成嵌入 Python 的 C++ 可执行源码（C++→Python）
│   ├── backends/
│   │   └── cpp_backend.py      # 调用 g++ 编译扩展 / 可执行文件 / 纯 C++
│   ├── runtime/
│   │   └── io.py               # cout / cin / endl / ends / flush
│   └── templates/              # Jinja2 模板（绑定代码、嵌入入口、项目骨架）
├── packaging/
│   └── hywpy_entry.py          # PyInstaller 打包入口
├── scripts/
│   └── build_exe.ps1           # 一键构建 dist/hywpy.exe
└── tests/                      # 单元测试、编译集成测试、端到端测试
```

## 开发

```bash
ruff check .
ruff format --check .
pytest
pytest --cov=hywpy --cov-report=term-missing
python -m build
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

- 测试包括前端解析/插值/内联 `def` 提取、类型编组、绑定生成、g++ 真实编译导入扩展与嵌入可执行程序、内联 `def` 端到端执行、缓存命中与端到端 `hywpy run` 子进程测试；没有 g++ 的环境会自动跳过编译类用例。
- 当前共 306 个测试，整体行覆盖率约 92%（目标 ≥ 80%）。

## Git 提交约定

遵循 [docs/technical-design.md](docs/technical-design.md) 第 15 节：小步原子提交、每个提交自洽且通过测试、新功能附带测试，使用 Conventional Commits：

```text
feat(frontend): interpolate host literals into embed blocks
feat(bridge): generate pybind11 module source
feat(backend): compile pybind11 extensions with g++
feat(codegen): generate Python entry with source map
feat(cli): add new, check, build and run commands
feat(cache): cache build artifacts by content hash
test(e2e): ...
docs: rewrite README for hybrid toolchain
```

## 路线图

- [x] 项目脚手架、依赖、CLI 骨架
- [x] `.hyproj` 配置解析与宿主语言推断
- [x] Lark 前端、嵌入块解析与拆分
- [x] 类型编组校验与 `$var` 编译期插值
- [x] pybind11 绑定代码生成、g++ 编译后端
- [x] Python 入口生成、source map、内容哈希缓存
- [x] `hywpy new / check / build / run`
- [x] C++ 宿主嵌入 Python（`pybind11::embed`，`py::call` / `.cast<T>()` / 迭代）
- [x] 纯 C++ `.cpp` 的检查、编译、运行与缓存
- [x] C++ 宿主内联 Python `def` 转译（生成包装函数、流式输出与嵌套调用）与 `.cpp` 自动识别
- [x] `hywpy check` 对 C++ 宿主生成源码执行 `g++ -fsyntax-only`
- [x] PyInstaller 打包独立可执行文件 `hywpy.exe`
- [ ] C++ 宿主中的 `cin >> x` / `cout << x` 语法转译、自定义异常映射
- [ ] `[bridge]` 的 GIL / 异常策略接入生成代码
- [ ] 内联 Python `def` 的 `$var` 插值与更多发行方式
