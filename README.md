# hywpy

hywpy 是把 **g++ 与 Python 缝合在一起**的混合编程工具链：在 `.hywpy` 文件里同时编写 Python 宿主代码和 C++ 嵌入代码，hywpy 自动生成 pybind11 绑定、调用 g++ 编译扩展，并在编译期完成类型校验、`$var` 插值与源码行号映射。C++ 宿主 `.hywpy` 会自动区分两种写法：**标准 C++ / OI 竞赛写法**（指针、STL、结构体、模板、类、Lambda 等）直接调用 g++ 原生编译为独立 `.exe`；**Python 风格转译写法**（内联 Python `def`、无分号赋值、Python 列表等）则转译为 Python 源码运行。

- 不修改 g++ / CPython
- Python 调用 C++：`cpp '''...'''` 块自动导出为 Python 函数（pybind11 扩展 + g++）
- 标准 C++ / OI 竞赛：C++ 宿主 `.hywpy` 与 `.cpp` 支持完整 C++17 语法（指针、STL、结构体、模板、类、Lambda、运算符重载、`bits/stdc++.h` 等），由 g++ 原生编译执行
- Python 风格 C++ 宿主转译：内联 Python `def`、`python '''...'''` 块、`a = 0` 变量、`a++` / `a--`、`std::cout` / `std::cin`、控制流与函数可转译为 Python 源码执行
- 纯 Python `.py` 与纯 C++ `.cpp` 源文件同样可以直接 `check` / `build` / `run`
- 详细的 rustc 风格中文诊断（错误码、文件行列、源码片段、插入符、修复提示）
- 可通过 PyInstaller 打包为单文件独立可执行程序 `hywpy.exe`（内置完整 CPython 标准库、扩展模块、运行依赖与 g++ 工具链，目标电脑无需安装 Python 或 g++）

> 当前版本 `0.2.0` 已支持 Python 宿主、C++ 宿主（标准 C++ 原生编译 + Python 风格转译）、纯 Python 与纯 C++ 模式，并附带 `hywpy.exe` 打包脚本。
> 仍在路线图中的特性见文末，完整设计见 [docs/technical-design.md](docs/technical-design.md)（该草案中的原生 `pybind11::embed` C++ 宿主方案已在 v0.2 改为转译执行，见下文）。

## 环境要求

- 直接使用 `dist\hywpy.exe`：目标电脑为 Windows x64，**不需要安装 Python，也不需要安装 g++ 或 MSYS2**；`hywpy.exe` 自带完整 Python 标准库与 g++ 工具链
- 从源码安装 / 开发：Python 3.10+、g++（MSYS2 UCRT64 的 g++ 16.x，用于测试以及重新打包时把工具链一并打入 `hywpy.exe`）、Git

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

`.hywpy` 是混合模式（`mode = "mixed"`）：未通过 `--host` 或 `.hyproj` 显式固定宿主时，hywpy 会根据文件内容自动判断宿主——含 `python '''...'''` 块、`#include`/`#define` 等预处理行、`int main(...)`、`using namespace std;`、`std::...`、`cout <<` / `cin >>` 等 C++ 宿主特征的文件自动按 **C++ 宿主**转译运行（`hywpy run main.hywpy` 直接可用）；否则按 **Python 宿主**运行（`cpp '''...'''` 块走 pybind11 扩展）。显式 `--host cpp` / `--host python`、`.hyproj` 的 `mode` 或 `host` 始终优先，不做自动切换。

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

### C++ 宿主：标准 C++ / OI 原生编译与 Python 风格转译


用 `--host cpp`（或 `.hyproj` 中 `host = "cpp"`）将 `.hywpy` 按 C++ 宿主处理；未显式固定宿主时，包含 C++ 宿主特征的 `.hywpy` 以及含内联 Python `def` 或 `python '''...'''` 块的 `.cpp` 也会自动识别为 C++ 宿主混合模式（Python 宿主文件里的 `cpp '''...'''` 块、注释和字符串不会误触发）。C++ 宿主在编译期把 C++ 风格代码转译为 Python 源码：`check` 做转译与 Python 语法检查，`build` 写出 `main.py` / `main.py.map`，`run` 直接交给 Python 解释器运行生成的 Python（不调用 g++），而新增的 `compile` 命令则把同一份转译后的 Python 嵌入 C++ 可执行文件（`g++` + `pybind11::embed`），生成可直接运行的 `.exe`。

```cpp
// counter.hywpy  →  hywpy run counter.hywpy（自动识别 C++ 宿主）
#include <iostream>

int main() {
    def add(a, b):            // Python def 直接嵌入
        return a + b
    a = 0
    a++;
    a--;
    a++;
    std::cout << a << std::endl;          // 1
    std::cout << add(3, 5) << std::endl;  // 8
    return 0;
}
```

输出 `1`、`8`。转译后的 `main.py` 类似：

```python
def add(a, b):
    return a + b
a = 0
a += 1
a -= 1
a += 1
print(a)
print(add(3, 5))
```

#### 支持转译的写法

- **Python 代码**：内联 `def 名称(...):`（按缩进识别函数体，支持单行套件）、C++ 大括号风格的 `def 名称(...) { ... }`（函数体按 C++ 转译规则展开为 Python 缩进代码），以及显式 `python '''...'''` / `python """..."""` 块；它们与转译出的 C++ 语句按源码行号顺序输出为 Python 代码，按 Python 语义依次执行。内联 `def` 行尾可以带 C++ `//` 注释，`def` 内的 Python 语法错误通过 `E1002` 映射回原始行号。
- **Python 表达式与 floor 除法**：支持直接写 Python 字面量与表达式（如 `arr = []`、`tree = [0] * (4 * n)`、`arr.append(x)`）；表达式中的 `//`（如 `mid = (l + r) // 2`）会识别为 Python floor 除法，而独立行、语句末尾或控制语句头部的 `//` 仍作为 C++ 注释忽略。
- **变量与赋值**：`a = 0` 定义 Python 变量 `a`；C++ 声明 `int a = 0;`、`double rate = 2.5;`、`bool ok = true;`、`std::string s = "hi";`、`std::vector<int> v = {1, 2, 3};` 会去掉类型、保留初值；无初值声明按类型给出 Python 默认值（`int`/`long`/`size_t` 等 → `0`，`float`/`double` → `0.0`，`bool` → `False`，`std::string` → `""`，`std::vector`/`deque` → `[]`，`std::map`/`set` → `{}`）。语句结尾的分号可写可不写（C++ 风格与按行 Python 风格都能解析）。
- **自增自减与复合赋值**：`a++`、`++a`、`a--`、`--a` 作为语句转成 `a += 1` / `a -= 1`；作为表达式（如 `std::cout << a++`）用 Python 海象运算符保持“先取值后自增”的语义；`+=`、`-=`、`*=`、`/=`、`%=` 等复合赋值保留。
- **输出**：`std::cout << x << " " << y << std::endl;`（或 `using namespace std;` 后的 `cout`）转成 `print(...)`：多个 `<<` 项之间用 `sep=""` 连接，遇到 `std::endl` 换行；无 `endl` 的语句使用 `end=""` 保持 C++ 不换行行为。`std::endl` 出现在链中间时会拆成多条 `print`；`std::flush` / `std::ends` 被忽略。
- **输入**：`std::cin >> a >> b;`（或 `cin`）转成从 `hywpy.runtime.cin` 读取：按变量声明的类型选择 `read_int()` / `read_float()` / `read_bool()`，字符串或其他情况用 `read_token()`。
- **控制流**：支持 `if (...) { ... } else if (...) { ... } else { ... }`、`while (...) { ... }`、C 风格 `for (int i = 0; i < n; i++) { ... }` 与范围 `for (auto x : values) { ... }`、`break` / `continue`；也支持 Python 冒号缩进风格 `for i in range(1, a):`、`if 条件:` / `elif 条件:` / `else:`、`while 条件:`（可嵌套，单行套件 `if x > 0: x -= 1` 也支持）；单一语句体（不写大括号）也支持。`for` 头部为简单 `<` / `<=` / `>` / `>=` / `!=` 与 `i++` / `i--` / `i += k` 时生成 Python `range(...)`，否则退化为 `while` + 原始初始化/步进语句。`do...while` 暂不支持（报 `E1003`）。
- **函数**：`main(...)` 展开为 Python 顶层代码；`main(int argc, char** argv)` 会自动注入 `argc = len(sys.argv)` 与 `argv = sys.argv`。其他 `返回类型 名称(参数) { ... }` 以及 `def 名称(参数) { ... }` 都转成 Python `def 名称(参数):`（忽略 C++ 类型、保留默认参数值），`return` 与 `void` 函数均可使用。
- **表达式**：`true` / `false` / `nullptr` / `NULL` → `True` / `False` / `None`；`&&` / `||` / `!` → `and` / `or` / `not`；三元 `cond ? a : b` → `(a if cond else b)`；`std::string(...)` / `std::to_string(...)` → `str(...)`；`v.size()` / `s.length()` → `len(...)`；`std::vector<int>{...}` → Python 列表；`py::call("名称", args...).cast<T>()` → `名称(args...)`（兼容早期 `python '''` 块示例的写法）。
- **忽略项**：`#include`、`#define` 等预处理行与 `using namespace std;` 被忽略；`//`（非 floor 除法上下文）与 `/* ... */` 注释被丢弃。
- **`$var` 插值**：显式 `python '''...'''` 块继续支持来自 C++ 宿主顶层字面量声明的 `$变量` 插值（`E2001` / `E2002`），在转译前完成替换；当前内联 `def` 暂不支持 `$var` 插值（需要插值时请放进显式 `python` 块）。
- **校验与诊断**：转译无法处理的写法（缺少 `main()`、括号不匹配、`do...while`、控制语句缺少括号、孤立 `else` 等）报 `E1003` 并附带原始行列、源码片段与插入符；转译后的 Python 语法错误与 Python 代码块的语法错误报 `E1002` 并映射回原 `.hywpy` / `.cpp` 行号。
- **标准 C++ / OI 竞赛写法（原生编译）**：如果 C++ 宿主源码是标准 C++（语句以 `;` / `{}` 结尾，包含常规 `#include`，没有内联/花括号 Python `def`、Python 列表、无分号 Python 语句等）, `hywpy` 会直接调用 g++ 按 C++17 原生编译与运行：
  - 完整支持 OI 常见写法：指针与动态内存（`new` / `delete`）、数组、`std::vector` / `std::map` / `std::set` / `std::queue` / `std::priority_queue` / `std::stack` / `std::deque` / `std::string`、STL 算法（`sort` / `lower_bound` / `unique` 等）、`struct` / `class`、模板、Lambda、引用、重载、`#define int long long`、`#include <bits/stdc++.h>`、`ios::sync_with_stdio(false)` 等。
  - `run` 用 g++ 编译并执行原生程序，运行后清理 `.hywpycache`；`compile` 只输出独立原生 `.exe`（不附带 `python313.dll` / `python313.zip` 等 Python 运行时文件）；`check` 使用 g++ `-fsyntax-only`；`build` 输出原生 `.exe`。
  - `.hywpy` 与 `.cpp` 都适用，显式 `--host cpp` 下标准 C++ 同样原生编译。
- **限制**：转译子集仅用于 Python 风格写法（如内联 Python `def`、花括号 `def f(...) { ... }`、无分号赋值、Python 列表、`python '''...'''` 块）；需要完整 C++ 语义、指针、STL 或高性能时直接写标准 C++，会自动走原生 g++ 编译。

### 纯 Python 与纯 C++

- `.py`：直接执行原文件；`check` 做语法检查，`build` 输出带恒等源码映射的 `main.py` 与 `main.py.map`。
- `.cpp` 与标准 C++ 写法的 `.hywpy`：直接调用 g++ 原生编译；`check` 使用 `g++ -fsyntax-only`（不产生产物），`build` 生成原生可执行文件，`run` 编译后执行并转发参数与退出码，`compile` 生成原生 `.exe`。`[cpp]` 的 `flags` / `includes` / `standard` / `compiler` 同样生效。g++ 调用会为 `.hywpy` 加上 `-x c++`，无需改扩展名。如果 `.cpp` / `.hywpy` 中出现内联 Python `def`、花括号 `def f(...) { ... }`、无分号 Python 风格语句或 `python '''...'''` 块，会自动按 Python 风格转译为 Python 并运行。

## CLI 用法

```bash
hywpy --version
hywpy info
hywpy new <name>
hywpy check <file> [--host cpp|python|mixed]
hywpy build <file> [-o <dir>] [--host cpp|python|mixed]
hywpy compile <file> [-o <dir>] [--host cpp|python|mixed]
hywpy run [--host cpp|python|mixed] <file> [args...]
```

| 命令 | 行为 |
|---|---|
| `hywpy new <name>` | 创建项目骨架（`.hyproj`、`main.hywpy`、`include/`） |
| `hywpy check <file>` | 标准 C++ / 纯 C++ 调用 `g++ -fsyntax-only`；Python 风格 C++ 宿主先转译为 Python 再检查语法；Python 宿主做类型校验与语法检查；不写任何产物 |
| `hywpy build <file>` | Python 宿主：生成 `main.py`、`main.py.map`、`_hywpy_ext.cpp` 并编译扩展；标准 C++ 宿主 / 纯 C++：编译原生可执行文件；Python 风格 C++ 宿主：转译输出 `main.py` 与 `main.py.map`。默认输出到 `build/<文件名>/`，`-o` 可覆盖 |
| `hywpy compile <file>` | 标准 C++ 宿主 / 纯 C++：直接编译为独立原生 `.exe`（只需 exe 本身，不附带 Python 运行时）；Python 风格 C++ 宿主：转译后生成嵌入 Python 的 C++ 包装源码并调用 g++ 编译为 `.exe`，同时在输出目录放好便携 Python 运行时（`python313.dll`、`python313.zip`、`DLLs/`、`tcl/`、`python313._pth` 等）。默认输出到 `build/<文件名>/`，`-o` 可覆盖 |
| `hywpy run <file>` | 构建后立即执行入口（Python 宿主 / Python 风格 C++ 宿主用 Python 运行 `main.py`，标准 C++ / 纯 C++ 直接运行原生可执行文件）；默认产物在 `.hywpycache/build/<文件名>/`，`args...` 原样传给程序。运行结束后自动删除项目根目录的 `.hywpycache/` 缓存目录（若存在旧名 `.hywcache/` 也一并删除） |
| `hywpy info` | 显示 hywpy / Python / 平台信息 |

补充：

- `--host` 优先级：命令行 `--host cpp|python`（强制）> `.hyproj` 的 `mode` / 显式 `host` > 文件扩展名（`.cpp` → cpp，`.py` → python，`.hywpy` → 混合模式，默认宿主 python）。
- 内容自动识别：当 `.hywpy` 没有显式 `--host cpp|python`，且 `.hyproj` 未设置 `mode = "cpp"|"python"`、未显式写 `host`（或没有 `.hyproj`）时，若内容呈现 C++ 宿主特征（`python '''...'''` 块、`#include`/`#define`/`#incldue` 等预处理行、`int main(...)`、`using namespace std;`、`std::...`、`cout <<` / `cin >>` 等组合），自动归为 C++ 宿主。归为 C++ 宿主后进一步区分：**标准 C++ / OI 写法**（以 `;` / `{}` 结束的语句、无 Python 风格标记）走 g++ 原生编译；**Python 风格写法**（内联/花括号 Python `def`、`python '''...'''` 块、Python 列表 `= []`、无分号赋值等）转译为 Python 运行。普通 Python 脚本（包括含 `def` 或仅以 `#` 注释提及 C++ 的文件）仍按 Python 宿主处理；显式 `--host python` 或 `.hyproj` 的 `host = "python"` 会关闭自动识别。
- C++ 宿主写法：标准 C++ / OI 写法直接 `hywpy run main.hywpy` 即可（自动用 g++ 原生编译）；也可用 `hywpy run --host cpp app.hywpy`，或在 `.hyproj` 中设置 `mode = "mixed"`、`host = "cpp"`。Python 风格写法同样支持自动识别或显式 `--host cpp`。含 Python `def` 或 `python '''...'''` 块的 `.cpp` 会自动识别为 Python 风格转译模式。
- Python 宿主与 C++ 宿主的 `build` 产物均可进入输出目录直接运行 `python main.py`（Python 宿主的扩展需与 `main.py` 同目录）；纯 C++ 直接运行生成的可执行文件。
- `compile` 产物：标准 C++ / OI 程序只生成一个独立的 `<文件名>.exe`（不依赖 Python 运行时）。Python 风格转译程序的输出目录包含 `<文件名>.exe` 及便携 Python 运行时：`main.exe` 须与其同目录的 `python313.dll`、`python313._pth`、`python313.zip`、`DLLs/`、`tcl/` 等一起拷贝/运行；运行时不需要系统安装 Python，可执行文件会通过本目录 `_pth` 找到完整标准库。输出目录还保留转译脚本对应的 C++ 源码（如 `main.cpp`）便于检查。
- 冻结版 `hywpy.exe` 内部使用隐藏的 `_python` 子命令运行生成的 Python 入口，复用打包进去的解释器与已加载的 `_hywpy_ext` 扩展。

### 独立可执行文件 `hywpy.exe`（v0.2）

在已安装开发依赖的虚拟环境中执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

产物为 `dist\hywpy.exe`（PyInstaller 单文件控制台程序，当前约 73 MB，内置完整 Python 运行时与 g++ 工具链）。脚本以 `packaging/hywpy_entry.py` 为入口，并打包：

- **完整 CPython 3.13 标准库**：`python_lib.zip`（全部标准库 `.py`，排除系统 Python 的 `site-packages` 和 `test` 测试目录）、`DLLs/` 扩展模块（`_sqlite3`、`_ssl`、`_decimal`、`_tkinter`、`_ctypes`、`_lzma`、`_bz2`、`_socket` 等及其依赖 DLL）、`tcl.zip`（Tcl/Tk 8.6 数据）。
- **完整 MSYS2 UCRT64 g++ 16.1.0 工具链**：`toolchain/toolchain.zip`（约 46 MB 压缩），内含 `g++.exe`、`cc1plus.exe`、`collect2.exe`、`as.exe`、`ld.exe`、C/C++/Win32 头文件、CRT 启动对象、`libstdc++.a` / `libgcc*` / Win32 导入库、工具链运行所需 DLL，以及供 pybind11 扩展编译使用的 Python `Include/` 头文件与 `libs/python313.lib`、`libs/python3.lib`。
- **运行依赖全量**：`hywpy`（全部子模块、`grammar.lark` 与全部模板，含 `hywpy.runtime`）、`lark`、`jinja2`、`markupsafe`、`pybind11`、`packaging`。

**懒解压与缓存**：为避免每次启动解压数千个文件，`python_lib.zip`、`tcl.zip` 与 `toolchain.zip` 只在真正需要时解压一次到用户缓存目录（默认 `%LOCALAPPDATA%\hywpy\python\` 与 `%LOCALAPPDATA%\hywpy\toolchain\`，可用环境变量 `HYWPY_PYTHON_CACHE` / `HYWPY_TOOLCHAIN_CACHE` 覆盖），之后复用缓存：

- 普通命令（`--version`、`info`、`new`、纯 Python）不会解压 g++；C++ 宿主的原生编译按需解压/加载内置 g++，Python 风格转译与纯 Python 不需要 g++。
- 用户 Python 脚本首次导入标准库缺失模块（如 `sqlite3`、`logging.handlers`、`email.mime.text`）时，`hywpy.frozen` 中的查找器才解压完整标准库，并修正 PyInstaller 提前从 PYZ 加载的 `logging`、`email` 等包的模块搜索路径。
- 首次导入 `tkinter` / `_tkinter` 时才解压 `tcl.zip` 并设置 `TCL_LIBRARY` / `TK_LIBRARY`。
- 首次需要 C++ 编译（Python 宿主 `cpp '''...'''` 扩展、纯 C++ 或其 `check`）时，`hywpy.toolchain` 才解压 g++ 工具链并把缓存中的 `bin/` 放到 `PATH` 最前面；`cpp_backend` 使用缓存里的 `python-include/` 编译 pybind11 扩展。生成的缓存目录约 200 MB，只需首次解压几秒。

使用方式：把 `hywpy.exe` 复制到任意目录，直接执行 `hywpy.exe new demo`、`hywpy.exe run demo\main.hywpy`、`hywpy.exe run --host cpp app.hywpy`、`hywpy.exe run script.py` 等，**无需安装 Python、g++、MSYS2、hywpy 或其任何 Python 依赖**。运行时注意：

- **无需 Python**：Python 宿主混合项目（`cpp '''...'''`）、C++ 宿主转译（`--host cpp`）与纯 Python 都由内置解释器 + 内置完整标准库运行；C++ 宿主生成 `main.py` 由内置解释器执行，不再链接外部 Python。
- **无需外部 g++**：Python 宿主 `cpp '''...'''` 扩展（编译 pybind11 `.pyd`）、标准 C++ / OI 宿主与纯 C++ 程序使用随 `hywpy.exe` 打包的 g++ 16.1.0 工具链（懒解压到缓存）；Python 风格转译与纯 Python 不需要 C++ 编译器。
- **离线验证**：把 `hywpy.exe` 复制到独立目录，`PATH` 仅保留 Windows 系统目录（没有 `python`、没有 `g++`、没有 MSYS2），并使用全新的空缓存目录，已验证：
  - 标准 C++ / OI `.hywpy`（`bits/stdc++.h`、STL、指针 `new/delete`、结构体、优先队列、排序/二分等）自动走原生编译，`run` / `check` / `build` / `compile` 正常，编译出的 exe 可脱离任何运行时独立运行；
  - `hywpy.exe run --host cpp counter.hywpy`（内联 `def` + `a++` / `a--` + `std::cout`）与 `std::cin` 输入、参数转发、`check` / `build` 均正常；
  - 纯 Python 脚本导入并实际使用 100 个标准库/运行依赖模块（`sqlite3`、`ssl`、`tkinter`、`csv`、`json`、`logging.handlers`、`email.mime.text`、`unittest.mock`、`asyncio`、`zoneinfo`、`lzma`、`bz2`、`decimal`、`ctypes`、`lark`、`jinja2`、`pybind11`、`hywpy.runtime` 等）全部成功；
  - `hywpy.exe new demo` + `hywpy.exe run demo\main.hywpy`（Python 宿主，用打包的 g++ 编译并加载 pybind11 扩展）输出 `7`、`[5, 4, 3, 1, 1]`；
  - 纯 C++ `native.cpp` 编译运行成功（排序并输出 `bundled g++ ok`）。
- 打包版本对应 Windows x64 / CPython 3.13 / MSYS2 UCRT64 g++ 16.1.0（扩展后缀 `.cp313-win_amd64.pyd`）；更换 Python 或 g++ 版本后请重新运行打包脚本。

### 缓存

`build` 会按「源文件内容 + 有效 `.hyproj` 配置 + hywpy 版本 + 宿主/模式 + Python 扩展后缀 + 模块名」计算内容哈希，把产物缓存到项目根目录的 `.hywpycache/<hash>/`。命中缓存时直接恢复产物并跳过 g++ 编译或转译；源码或配置变化会自动生成新缓存条目（C++ 宿主转译缓存使用 `host = "cpp-transpile"`，新增的 `compile` 使用 `host = "cpp-compile"`，不会与旧的原生嵌入产物混淆）。`run` 为一次性执行：完成后会自动清理 `.hywpycache/`（以及旧名 `.hywcache/`），不在源码目录留下缓存目录；需要保留构建产物时请使用 `build` 或 `compile`。

### 源码映射

- Python 宿主：生成的 `main.py` 尽量保持宿主代码原始行号——第一个 `cpp` 块被替换为 `from _hywpy_ext import <导出函数...>` 及等量空行，其余块替换为等量空行。
- C++ 宿主：转译器为每一行生成的 Python 记录其来源行（内联 `def` 与 `python` 块按原始行号映射），语法错误据此定位回 `.hywpy` / `.cpp`。
- 两种模式的 `main.py.map` 都记录每一生成行对应的原始行号：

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
| `E1002` | Python 宿主 / 嵌入 Python 块 / 内联 Python `def` / C++ 宿主转译结果的 Python 语法错误（行列映射回原文） |
| `E1003` | C++ 宿主转译失败（缺少 `main()`、括号不匹配、`do...while`、控制语句格式错误、孤立 `else` 等） |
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
| `E5001` | g++ 编译失败（Python 宿主绑定扩展、纯 C++，以及库内保留的原生嵌入路径） |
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
- `std::cin >> x` / `std::cout << x` 在 C++ 宿主转译时接入上述运行时：输出转成 `print`，输入按声明类型调用 `cin.read_*()`；原生 C++ 扩展与纯 C++ 直接使用标准 `std::cin` / `std::cout`。
- `hywpy.runtime.io` 为 C++ 宿主转译与 Python 侧桥接提供输入输出基础实现。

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
│   ├── cli.py                  # new / check / build / compile / run / info
│   ├── builder.py              # check / build / compile 流程编排、语法映射
│   ├── codegen.py              # 生成 Python 入口与 source map
│   ├── cache.py                # 内容哈希缓存（.hywpycache）
│   ├── runtime_bundle.py       # 为 compile 输出目录放置便携 Python 运行时
│   ├── frozen.py               # 冻结版 hywpy.exe 运行时引导（懒解压标准库/Tcl/Tk）
│   ├── toolchain.py            # 冻结版打包的 g++ 工具链懒解压与 PATH 激活
│   ├── config.py               # .hyproj 解析与宿主语言解析
│   ├── errors.py               # 错误码与 rustc 风格诊断格式化
│   ├── frontend/
│   │   ├── grammar.lark        # Lark 语法（单一事实来源）
│   │   ├── parser.py           # 解析为 Module / HostCode / EmbedBlock
│   │   ├── splitter.py         # 按语言拆分宿主片段与嵌入块
│   │   ├── ast_nodes.py        # AST 节点
│   │   ├── inline_python.py    # 提取 C++ 宿主中的内联 Python def（v0.2）
│   │   ├── cpp_transpile.py    # C++ 宿主 → Python 源码转译器（v0.2）
│   │   └── interpolation.py    # $var 编译期插值
│   ├── bridge/
│   │   ├── marshalling.py      # 类型编组规则与校验
│   │   ├── cpp_scan.py         # 顶层 C++ 函数签名扫描
│   │   ├── binding_gen.py      # 生成 pybind11 模块源码（Python→C++）
│   │   ├── embed_gen.py        # 生成嵌入 Python 的原生宿主 C++ 源码
│   │   └── script_embed_gen.py # 生成嵌入转译后 Python 脚本的 C++ 可执行源码
│   ├── backends/
│   │   └── cpp_backend.py      # 调用 g++ 编译扩展 / 可执行文件 / 纯 C++
│   ├── runtime/
│   │   └── io.py               # cout / cin / endl / ends / flush
│   └── templates/              # Jinja2 模板（绑定代码、嵌入入口、Python 脚本嵌入、项目骨架）
├── packaging/
│   └── hywpy_entry.py          # PyInstaller 打包入口
├── scripts/
│   ├── build_exe.ps1           # 一键构建 dist/hywpy.exe（打包 Python + g++）
│   ├── pack_directory.py       # 把标准库/Tcl/Tk 目录压成带版本号的 zip
│   └── stage_toolchain.py      # 从 MSYS2 UCRT64 提取最小独立 g++ 工具链并压缩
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

- 测试包括前端解析/插值/内联 `def` 提取、C++ 宿主 → Python 转译（变量/自增自减/控制流/函数/输入输出/大括号 `def`、`//` floor 除法/错误行号映射）、类型编组、绑定生成、g++ 真实编译导入扩展、原生嵌入生成器回归、`compile` 生成 C++ 可执行文件与便携 Python 运行时、`run` 清理缓存目录、冻结运行时引导（标准库/Tcl 懒解压、预加载包重定向）、内置 g++ 工具链解压缓存、缓存命中与端到端 `hywpy run` 子进程测试；没有 g++ 的环境会自动跳过编译类用例。
- 当前共 422 个测试，整体行覆盖率约 90%（目标 ≥ 80%）。
- 重新打包 `hywpy.exe` 需要本机安装 MSYS2 UCRT64 g++（`scripts/stage_toolchain.py` 会把它精简打包；也可用 `-Gpp <路径>` 指定）。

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
- [x] C++ 宿主转译为 Python 执行（`a = 0` 变量、`a++` / `a--`、`std::cout` / `std::cin`、控制流、函数、内联 Python `def`、`py::call` 兼容）
- [x] `.cpp` 混合写法自动识别；`hywpy check` 对 C++ 宿主转译结果做 Python 语法校验并映射回原行号
- [x] 较早期版本中的原生嵌入路径（`pybind11::embed` 生成器）仍保留在库内
- [x] PyInstaller 打包独立可执行文件 `hywpy.exe`
- [x] `hywpy.exe` 内置完整 CPython 标准库、Tcl/Tk 与依赖（懒解压缓存），目标机器无需 Python
- [x] `hywpy.exe` 内置 g++ 16.1.0 工具链（头文件/CRT/运行库/DLL/Python Include，懒解压缓存），目标机器无需 g++ 或 MSYS2
- [x] `hywpy compile` 把 C++ 宿主转译结果嵌入 C++ 可执行文件，并附带便携 Python 运行时目录（无系统 Python 也能运行）
- [x] `hywpy run` 执行后自动清理 `.hywpycache/`（及旧名 `.hywcache/`）
- [x] 标准 C++ / OI 竞赛写法原生 g++ 编译（指针、STL、结构体、模板、类、Lambda、`bits/stdc++.h` 等）
- [x] C++ 宿主自动区分标准 C++（原生编译）与 Python 风格转译写法
- [ ] 更完整的 Python 风格转译子集（仅针对 Python 风格方言）
- [ ] 原生嵌入路径的 `[bridge]` GIL / 异常策略接入
- [ ] 内联 Python `def` 的 `$var` 插值与更多发行方式
