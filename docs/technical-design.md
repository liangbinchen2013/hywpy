# hywpy 技术设计文档

> 项目代号：**hywpy**（Python++ / C++×Python 混合语言系统）
> 文档版本：v0.2（Design Draft，待评审）
> 更新日期：2026-12-19
> 状态：设计阶段，**尚未实现**
> 读者：开发团队

---

> ## ⚠️ 开发铁律：Git 小步提交
>
> 本项目**强制要求**小步提交（small, atomic commits）。任何开发任务都必须拆解为
> 若干个「可独立编译 / 可独立测试 / 单一职责」的最小单元，**每完成一个单元立即提交**。
> 严禁攒一堆改动最后一次性提交（big-bang commit）。详见 [第 15 节 Git 工作流与提交规范](#15-git-工作流与提交规范重点)。

---

## 1. 概述

### 1.1 一句话定义

**hywpy = "g++ 与 Python 的缝合层"**：一套让 C++ 与 Python 能在**同一个项目、甚至同一个文件里无缝共存、互相调用**的编译系统与运行时。开发者可以自由选择纯 C++、纯 Python，或两者混合——由 hywpy 负责编译、链接、桥接与类型互通。

### 1.2 核心愿景

```
        ┌─────────────────────────────────────────┐
        │            hywpy 混合语言系统            │
        │                                         │
        │   C++ 引擎  ←── 桥接层 ──→  Python 引擎  │
        │   (g++)        (FFI)       (CPython)    │
        └─────────────────────────────────────────┘
              ↕                ↕                ↕
        纯 C++ 模式       混合模式          纯 Python 模式
```

- **纯 C++ 模式**：标准 C++ 源码由 g++ 编译，行为等同原生 C++（含 `cin`/`cout`）。
- **纯 Python 模式**：标准 Python 源码由 CPython 执行，零额外开销。
- **混合模式**：C++ 与 Python 代码互相嵌入、双向调用、共享数据——这是项目的灵魂。

### 1.3 实现方式（关键）

**不修改 g++，不修改 CPython**。hywpy 是一个**编译编排器 + 桥接代码生成器 + 轻量运行时**：

```
.hywpy 混合源码
   │
   ├─ 前端拆分 → C++ 片段 ──> g++ 编译 ──> 共享库 / 可执行
   │
   ├─ 前端拆分 → Python 片段 ──> CPython 执行 / 打包
   │
   └─ 桥接生成器 ──> 胶水代码（pybind11）──> 双向互通
```

### 1.4 设计原则

1. **双引擎，零侵入**：复用成熟的 g++ 与 CPython，不改编译器、不改解释器。
2. **双向互操作**：C++ 能调 Python，Python 也能调 C++，数据自由流动。
3. **渐进增强**：v0.1 做到「能混写、能互调」，v1 再追求性能与工程化。
4. **产物可调试**：生成的代码保留 source map，报错能定位回 `.hywpy` 原始行列。
5. **小步提交**：每个功能点独立提交，提交即处于可测试状态。

---

## 2. 背景与动机

### 2.1 痛点

现实中 C++ 与 Python 的协作普遍存在，但现有方案都各有缺陷：

| 现有方案 | 优点 | 痛点 |
|---|---|---|
| 手写 ctypes / cffi | 无需编译改造 | 类型全靠手动，易错，维护成本高 |
| 手写 pybind11 绑定 | 类型安全、性能好 | 需要单独写绑定代码，C++/Python 两套心智 |
| Cython | Python 转 C 提速 | 是「Python 的 C 化」，不是「C++ 与 Python 缝合」 |
| 子进程 + 文件/管道通信 | 简单 | 性能差、类型丢失、错误处理弱 |
| 各自独立模块 + REST/RPC | 解耦 | 延迟高、部署复杂、失去同进程优势 |

**核心缺口**：缺少一个「同一份源码里自然混写两种语言、自动完成绑定与类型互通」的工具。

### 2.2 动机

- 让 C++ 的性能关键模块与 Python 的生态 / 胶水能力在**同一进程**里协作。
- 降低跨语言开发的样板代码（binding boilerplate）到接近零。
- 教学 / 竞赛 / 研究场景：同一份代码里既有 `cout << x` 也有 `import numpy`，无需切换工程。
- 延续上一版 cin/cout 语法糖的诉求——它天然是「C++ 模式」的一部分。

---

## 3. 目标与非目标

### 3.1 v0.1（MVP）目标

- [x] 三种模式：C++ / Python / 混合，可显式指定或按文件扩展名推断
- [x] `.hywpy` 混合源文件：支持双向嵌入代码块
- [x] Python → C++ 调用：自动 pybind11 绑定生成
- [x] C++ → Python 调用：pybind11::embed 嵌入解释器
- [x] 基础类型互通：标量、string、vector/list、map/dict
- [x] C++ 模式兼容：`cin` / `cout` / `endl`、`#include`、`using namespace`
- [x] CLI：`hywpy run` / `build` / `check` / `new`
- [x] 带行列号的语法 / 语义错误提示
- [x] 单元测试 + 黄金文件测试 + 端到端互调测试

### 3.2 非目标（明确不做）

- 不修改 g++ 或 CPython 本身
- 不支持 C++ 全部语言特性的自动绑定（模板元编程、复杂重载、指针算术——需手动绑定）
- 不追求 Cython 级别的性能优化
- 不做跨进程分布式通信（定位是同进程缝合）
- 不做通用包管理器（复用 pip / conan / vcpkg 即可）

---

## 4. 核心概念与术语

| 术语 | 说明 |
|---|---|
| `.hywpy` | hywpy 混合源文件后缀 |
| `.hyproj` | 项目配置文件（TOML），声明模式、依赖、编译选项 |
| 双引擎 | C++ 引擎（g++）与 Python 引擎（CPython）的合称 |
| 桥接层（bridge） | 基于 pybind11 的双向 FFI 层 |
| 宿主语言（host） | 文件/项目的主要语言，决定入口点归属 |
| 嵌入块（embed block） | 在宿主语言中嵌入的另一语言代码块 |
| 编组（marshalling） | C++ 类型 ↔ Python 类型的自动转换 |
| 绑定生成（binding gen） | 自动生成 pybind11 胶水代码的过程 |
| GIL | Python 全局解释器锁，跨语言调用时的关键约束 |
| source map | 生成代码行号 → 原始 `.hywpy` 行号的映射 |

---

## 5. 三种工作模式

| 模式 | 入口 | 编译/执行链 | 适用场景 |
|---|---|---|---|
| **C++ 模式** | `main.cpp` 或 `.hywpy --host=cpp` | `g++ → 可执行文件`（可内嵌 Python） | 性能敏感、系统编程、保留 cin/cout 习惯 |
| **Python 模式** | `main.py` 或 `.hywpy --host=python` | `CPython 执行`（可加载 C++ 扩展） | 快速开发、生态丰富、胶水脚本 |
| **混合模式** | `.hywpy`（默认） | 拆分 → 分别编译 → 桥接 → 统一入口 | 两语言互调、共享数据、渐进迁移 |

**模式判定规则**（优先级从高到低）：

1. CLI 显式参数 `--host=cpp|python|mixed`
2. `.hyproj` 中的 `mode` 字段
3. 文件扩展名：`.cpp/.cc/.hpp` → C++，`.py` → Python，`.hywpy` → mixed

---

## 6. 整体架构

### 6.1 编译流水线

```
                ┌──────────────────┐
                │   .hywpy 源码    │
                │  / .hyproj 配置  │
                └────────┬─────────┘
                         ▼
              [1] 前端 Frontend（Lark）
                 词法 → 语法 → CST
                 识别宿主代码 + 嵌入块
                         ▼
              [2] 拆分器 Splitter
                 按语言切分为 IR 片段
                         ▼
          ┌──────────────┴──────────────┐
          ▼                             ▼
   [3a] C++ 代码生成              [3b] Python 代码生成
   生成 .cpp + pybind11 绑定       生成 .py + bridge import
          ▼                             ▼
   [4a] g++ 编译 → .so/.o          [4b] CPython 字节码 / 打包
          └──────────────┬──────────────┘
                         ▼
              [5] 链接与入口生成
                 根据 host 生成统一入口
                         ▼
              [6] 产物：可执行文件 / Python 包
```

### 6.2 模块划分

```
hywpy/
├── __init__.py
├── cli.py                # 命令行：run / build / check / new
├── config.py             # .hyproj 配置解析（TOML）
├── frontend/
│   ├── lexer.py          # 词法分析（Lark）
│   ├── grammar.lark      # 语法规则（单一事实来源）
│   ├── parser.py         # Parser 封装 → CST
│   ├── splitter.py       # 按语言拆分 CST 片段
│   └── ast_nodes.py      # 扩展 AST 节点定义
├── bridge/
│   ├── binding_gen.py    # 生成 pybind11 绑定代码（Py→C++）
│   ├── embed_gen.py      # 生成 pybind11::embed 代码（C++→Py）
│   ├── marshalling.py    # 类型编组规则表
│   └── exceptions.py     # 异常跨语言映射
├── backends/
│   ├── cpp_backend.py    # 调用 g++，管理编译产物
│   └── py_backend.py     # CPython 执行 / 打包
├── lowering.py           # 扩展 AST → 目标语言 AST
├── codegen.py            # AST → 源码 + source map
├── symbols.py            # 符号表：跨语言变量类型追踪
├── errors.py             # 错误类型、错误码、格式化
├── cache.py              # 编译缓存（内容 hash）
├── runtime/
│   ├── __init__.py
│   ├── io.py             # _Cout / _Cin / endl（C++ 模式兼容）
│   └── bridge.py         # 运行时辅助：GIL、对象生命周期
└── templates/            # 生成代码的模板（Jinja2）
    ├── pybind_module.cpp.j2
    ├── embed_main.cpp.j2
    └── python_entry.py.j2
tests/
├── test_frontend*.py
├── test_bridge*.py
├── test_backends*.py
├── test_e2e.py           # 端到端双向互调
└── goldens/
```

### 6.3 关键设计决策（ADR 摘要）

| 编号 | 决策 | 理由 |
|---|---|---|
| ADR-001 | 双引擎缝合，不改 g++/CPython | 复用成熟工具链，零侵入、可维护 |
| ADR-002 | pybind11 作为桥接层 | 双向支持、类型自动转换、头文件库无额外依赖 |
| ADR-003 | `cout` 运行时重载 + `cin` 转译 | cin 拿不到左值引用，必须转译（见 7.4） |
| ADR-004 | 编译期缝合为主，运行时加载为辅 | 产物稳定、可缓存、启动快 |
| ADR-005 | Lark 作为前端解析框架 | 声明式语法、错误定位好、支持 CST |
| ADR-006 | 符号表驱动跨语言类型解析 | 静态线索决定编组方式与 cin caster |
| ADR-007 | 生成可读源码而非直接 exec | 可调试、可审查、便于 golden 测试 |

---

## 7. 语法设计

### 7.1 C++ 模式

完全兼容标准 C++，含上一版的 cin/cout 语法糖：

```cpp
#include <iostream>
using namespace std;

int main() {
    int a, b;
    cin >> a >> b;
    cout << "sum=" << a + b << endl;
    return 0;
}
```

### 7.2 Python 模式

完全兼容标准 Python：

```python
import math
print(math.sqrt(16))
```

### 7.3 混合模式（核心）

#### 7.3.1 Python 宿主，嵌入 C++（Python 调 C++）

```python
# main.hywpy  (host = python)
import math

cpp '''
#include <vector>
#include <algorithm>

std::vector<int> sort_desc(std::vector<int> v) {
    std::sort(v.begin(), v.end(), std::greater<int>());
    return v;
}

int add(int a, int b) { return a + b; }
'''

# ↓ 以下为 Python 代码，可直接调用上面编译出的 C++ 函数
data = [3, 1, 4, 1, 5]
print(add(3, 4))          # 7
print(sort_desc(data))    # [5, 4, 3, 1, 1]   (list ← vector)
```

**说明**：`cpp '''...'''` 块内的 C++ 代码由 g++ 编译为共享库，hywpy 自动生成 pybind11 绑定，使 `add` / `sort_desc` 成为可直接调用的 Python 函数。参数与返回值自动编组。

#### 7.3.2 C++ 宿主，嵌入 Python（C++ 调 Python）

```cpp
// main.hywpy  (host = cpp)
#include <iostream>
#include <vector>

python '''
import math

def process(data):
    return sorted(data, reverse=True)
'''

int main() {
    std::vector<int> v{3, 1, 4, 1, 5};
    auto result = py::call("process", v);   // 调用 Python 函数
    for (int x : result) std::cout << x << " ";
    std::cout << std::endl;
    return 0;
}
```

**说明**：`python '''...'''` 块内的 Python 代码在 C++ 程序启动时由 pybind11::embed 加载，`py::call` 提供类型安全的调用接口，`result` 自动从 Python list 转为 `std::vector<int>`。

#### 7.3.3 双向插值（在嵌入块中引用宿主变量）

```python
# main.hywpy  (host = python)
N = 10

cpp '''
int scale(int x) { return x * $N; }   // $N 在编译期由 Python 变量 N 替换
'''

print(scale(5))   # 50
```

> `$var` 插值在**编译期**由前端完成，宿主变量的值被写入生成代码。仅支持字面量类型（int/float/string/bool）。

### 7.4 cin/cout 兼容层设计（C++ 模式子集）

这一部分是上一版的核心结论，保留为 C++ 模式的实现细节：

- **`cout << x` 用运行时运算符重载**（无需转译）：
  ```python
  class _Cout:
      def __lshift__(self, item):
          sys.stdout.write(_to_str(item))
          return self   # 返回 self 支持链式
  ```
- **`cin >> x` 必须转译**：`>>` 右侧作为值传入，运行时拿不到左值引用，无法写回变量。
- **符号表驱动 caster**：`int x; cin >> x;` → `x = int(_read_token())`；未声明变量按 string 处理并告警。
- **语义映射表**：

| hywpy(C++ 模式) | 降级产物 |
|---|---|
| `cout << "x=" << x << endl;` | `cout << "x=" << x << endl`（运行时重载） |
| `cin >> a >> b;`（int） | `_t = _read_tokens(2); a = int(_t[0]); b = int(_t[1])` |
| `int x = 5;` | `x = 5` |
| `#include <iostream>` / `using namespace std;` | no-op |

---

## 8. 桥接层设计（核心）

### 8.1 技术选型：pybind11

| 候选 | 结论 |
|---|---|
| pybind11 | ✅ 选用：双向支持、类型自动转换、头文件库、社区成熟 |
| ctypes | ❌ 仅 Py→C，类型全手动 |
| cffi | ❌ 偏 C，C++ 类支持弱 |
| Boost.Python | ❌ 重、编译慢、绑定冗长 |
| Python C API 裸写 | ❌ 样板代码多、易内存错误 |

### 8.2 Python → C++ 调用

`binding_gen.py` 读取 C++ 片段，自动生成：

```cpp
// 生成物：_hywpy_bindings.cpp
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>   // vector/list, map/dict 自动转换
namespace py = pybind11;

PYBIND11_MODULE(_hywpy_ext, m) {
    m.def("add", &add, "两数相加");
    m.def("sort_desc", &sort_desc);
}
```

g++ 编译为 `_hywpy_ext.so`，Python 侧 `import _hywpy_ext` 即可调用。

### 8.3 C++ → Python 调用

`embed_gen.py` 生成入口包装：

```cpp
// 生成物：_hywpy_embed.cpp
#include <pybind11/embed.h>
namespace py = pybind11;

namespace hywpy {
    py::object init_python() {
        static py::scoped_interpreter guard{};   // 启动解释器
        py::exec(R"PY(
            # 嵌入的 Python 代码
            import math
            def process(data): return sorted(data, reverse=True)
        )PY");
        return py::module_::main().attr("process");
    }
}
```

`py::call("process", v)` 由运行时提供，内部完成 GIL 获取、参数编组、异常捕获。

### 8.4 类型编组规则表

| C++ 类型 | Python 类型 | 方式 |
|---|---|---|
| `int` / `long` / `double` / `bool` | `int` / `float` / `bool` | pybind11 内建 |
| `std::string` | `str` | pybind11 内建 |
| `std::vector<T>` | `list` | `pybind11/stl.h` |
| `std::map<K,V>` | `dict` | `pybind11/stl.h` |
| `std::tuple<...>` | `tuple` | pybind11 内建 |
| `std::optional<T>` | `T` 或 `None` | `pybind11/stl.h` |
| 自定义 class | Python class | `py::class_<T>` 绑定（v0.2） |

> 复杂模板 / 指针类型需手动标注绑定，v0.1 给出清晰的「不支持」错误提示。

### 8.5 GIL 管理

- **C++ → Python**：调用前必须获取 GIL。运行时用 `py::gil_scoped_acquire guard;` 自动加/解锁。
- **Python → C++**：长时间运行的 C++ 函数应释放 GIL，用 `py::gil_scoped_release`，避免阻塞 Python 线程。
- **生成代码约定**：所有跨语言调用点由 hywpy 自动插入 GIL 管理代码，开发者无需手动处理。

### 8.6 异常跨语言映射

| 方向 | 机制 |
|---|---|
| C++ → Python | `py::register_exception` 将自定义 C++ 异常注册为 Python 异常类；未知异常转 `RuntimeError` |
| Python → C++ | `py::error_already_set` 捕获 Python 异常，转为 C++ 异常或返回错误码 |

**约定**：跨语言异常必须携带原始类型名与消息，不允许静默吞掉。

### 8.7 内存与对象生命周期

- C++ 对象交给 Python 时，pybind11 默认用 `std::unique_ptr` holder 管理，引用计数归零时析构。
- Python 对象在 C++ 侧用 `py::object` 持有（内部引用计数）。
- 禁止跨语言传递栈上对象地址；hywpy 在生成绑定时检测并以 `E4xxx` 报错。

---

## 9. 编译流程详解

以 `hywpy build main.hywpy --host=python` 为例：

1. **解析配置**：读取 `.hyproj`（若存在），合并 CLI 参数。
2. **前端解析**：Lark 词法/语法分析 → CST，识别 `cpp '''...'''` 嵌入块。
3. **拆分**：CST 拆为 Python 主代码片段 + C++ 嵌入块片段。
4. **绑定生成**：`binding_gen.py` 为 C++ 函数生成 pybind11 模块源码。
5. **C++ 编译**：`cpp_backend.py` 调用 `g++ -shared -fPIC ... -o _hywpy_ext.so`。
6. **Python 代码生成**：`codegen.py` 输出 `main.py`，注入 `import _hywpy_ext`。
7. **source map**：记录生成行号 → 原始行号映射，写入 `main.py.map`。
8. **缓存**：按源文件内容 hash 缓存第 4～7 步产物到 `.hywpycache/`。
9. **入口生成**：按 host 生成统一入口（Python 包或 C++ 可执行文件）。

`hywpy run` = `build` + 立即执行入口。

---

## 10. 项目配置（.hyproj）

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
packages = ["numpy>=1.24"]

[bridge]
exceptions = "propagate"   # propagate | wrap
gil = "auto"               # auto | manual
```

配置由 `config.py` 解析，CLI 参数优先级更高。

---

## 11. 运行时库

```python
# hywpy/runtime/__init__.py
from .io import cout, cin, endl, ends, flush          # C++ 模式兼容
from .bridge import call, gil_acquire, marshal        # 混合模式辅助
```

- `io.py`：`_Cout` / `_Cin` 实现，见 7.4。
- `bridge.py`：`call` 封装跨语言调用，`gil_acquire` 上下文管理器，`marshal` 类型编组辅助。

---

## 12. 错误处理

### 12.1 错误码体系

| 前缀 | 类别 | 示例 |
|---|---|---|
| `E1xxx` | 词法 / 语法错误 | `E1001` 未预期的字符 |
| `E2xxx` | 语义错误 | `E2001` 未声明变量、`E2002` 类型不匹配 |
| `E3xxx` | 文件 / 配置错误 | `E3001` 源文件不存在 |
| `E4xxx` | 桥接错误 | `E4001` 不支持的跨语言类型、`E4002` 跨语言传递栈对象 |
| `E5xxx` | 编译 / 链接错误 | `E5001` g++ 编译失败 |
| `W2xxx` | 警告 | `W2001` 变量未声明类型 |

### 12.2 错误输出格式

```
error[E4001]: 不支持的跨语言类型 'int*'
  --> main.hywpy:12:5
   |
12 | cpp ''' int* p = get(); ... '''
   |     ^^^^^^^^^^^^^^^
   |
   = 提示: 指针类型需手动绑定，参见文档 8.4 节
```

要求：文件名、行号、列号、源码片段、插入符指示、修复提示一应俱全；桥接错误必须说明「为什么不支持」与「如何手动处理」。

---

## 13. 测试策略

| 层级 | 内容 | 工具 |
|---|---|---|
| 单元测试 | 前端各模块、绑定生成、类型编组、错误处理 | pytest |
| 黄金文件测试 | `.hywpy` → 期望生成的 `.cpp` / `.py` 逐字比对 | pytest + golden |
| 编译测试 | 生成的 C++ 能被 g++ 成功编译 | pytest subprocess(g++) |
| 互调测试 | Py→C++、C++→Py 双向调用，验证返回值 | pytest + capsys |
| 类型编组测试 | vector/list、map/dict 等转换正确性 | pytest |
| 端到端测试 | 完整 `hywpy run` 流程，比对 stdout | pytest subprocess |
| 覆盖率 | 整体行覆盖率目标 ≥ 80% | pytest-cov |

**测试原则**：每个功能点的提交必须附带对应测试；测试失败不允许提交（见第 15 节）。

---

## 14. 构建与发布

- 打包：`pyproject.toml` + hatchling（或 poetry）
- 运行环境：Python 3.10+、g++（支持 C++17）
- 依赖：`lark`（解析）、`pybind11`（桥接），其余尽量零依赖
- 安装：`pip install hywpy`
- CLI 子命令：
  - `hywpy new <name>`：创建项目骨架（含 `.hyproj`）
  - `hywpy run <file>`：构建并立即运行
  - `hywpy build <file> -o <dir>`：只构建，输出产物
  - `hywpy check <file>`：语法 / 语义检查，不生成产物
- 缓存：内容 hash 缓存到 `.hywpycache/`，命中则跳过编译

---

## 15. Git 工作流与提交规范（重点）

> **本章是全项目强制规范。违反小步提交原则的 PR 一律打回。**

### 15.1 为什么必须小步提交

- **可回滚**：一个提交只做一件事，出问题时能精确回滚，不误伤其他改动。
- **可审查**：reviewer 能在几十行的 diff 里看清意图，大 diff 必然 review 质量下降。
- **可定位**：`git bisect` 只有在原子提交下才有意义。
- **可并行**：小提交更容易 rebase、cherry-pick、解决冲突。

### 15.2 核心规则

1. **一个提交只做一件事**：要么加一个 token 规则，要么加一个 AST 节点，要么加一条类型编组，要么修一个 bug——不要混在一起。
2. **每个提交必须自洽**：提交后代码应能通过测试（至少不比提交前更差）。不允许提交「写完一半、测试全红」的状态。
3. **测试先行或同步**：新增功能点的提交必须同时带上对应测试。
4. **频繁提交**：完成一个可验证的最小单元就提交，不要攒。宁可一天 10 个小提交，不要一周 1 个大提交。
5. **提交信息规范**：采用 Conventional Commits。

### 15.3 提交信息格式

```
<type>(<scope>): <subject>

<body（可选）>

<footer（可选）>
```

- `type`：`feat` / `fix` / `docs` / `test` / `refactor` / `chore` / `perf`
- `scope`：模块名，如 `frontend` / `bridge` / `backend` / `runtime` / `cli`
- `subject`：祈使句、小写开头、不超过 50 字符、结尾不加句号

示例：

```
feat(bridge): 新增 vector/list 类型编组规则
feat(frontend): 支持 python '''...''' 嵌入块解析
fix(bridge): 修复 C++→Py 调用时 GIL 未释放导致的死锁
test(e2e): 补充 Python 调用 C++ add() 的端到端测试
docs: 记录 ADR-002 桥接层选型
chore: 初始化 pyproject.toml 与 pytest 配置
```

### 15.4 分支策略

- `main`：受保护分支，只接受通过 CI 的 PR，保持随时可发布。
- 功能分支：`feat/<简短描述>`，如 `feat/py-to-cpp-binding`。
- 修复分支：`fix/<简短描述>`。
- 分支生命周期尽量短（1～3 天），及时合并并删除。

### 15.5 首个 Sprint 的推荐提交序列（示范「小步」）

以下是「打通 Python 调 C++ add()」应有的提交粒度，**绝不是 1 个提交**：

```
1.  chore: 初始化项目骨架与 pyproject.toml
2.  chore: 配置 pytest 与目录结构
3.  feat(frontend): 新增 cpp '''...''' 嵌入块的词法规则
4.  test(frontend): 测试嵌入块 token 切分
5.  feat(frontend): 定义嵌入块语法规则
6.  test(frontend): 测试嵌入块可被解析为 CST
7.  feat(frontend): 新增 EmbedBlock AST 节点
8.  feat(frontend): 实现 splitter 按语言拆分
9.  test(frontend): 覆盖 cpp/python 双向拆分
10. feat(bridge): 实现标量类型的 pybind11 绑定生成
11. test(bridge): 校验生成的绑定代码文本
12. feat(backend): 接入 g++ 编译为 .so
13. test(backend): 验证 .so 可被编译产出
14. feat(codegen): 生成 Python 入口并注入 import
15. test(codegen): 补充黄金文件测试
16. feat(e2e): 打通 Python 调用 C++ add() 全流程
17. test(e2e): 端到端验证 add(3,4)==7
18. docs: 更新 README 的 Py→C++ 用法
```

> 每一步都可编译、可测试、可独立回滚——这就是「小步提交」的落地形态。

### 15.6 提交前检查清单（Definition of Done）

- [ ] `pytest` 全部通过
- [ ] 新增 / 修改的功能有对应测试
- [ ] 代码格式化与 lint 通过（如 ruff / black）
- [ ] diff 只包含一个关注点
- [ ] 提交信息符合 Conventional Commits
- [ ] 提交后仓库处于可用状态

---

## 16. 开发路线图

| 阶段 | 内容 | 交付物 | 提交策略 |
|---|---|---|---|
| Sprint 0 | 脚手架、CLI 骨架、空编译管道 | 能跑通 `hywpy --help` | 拆为 ≥3 个小提交 |
| Sprint 1 | 前端：词法/语法/拆分器（嵌入块） | 能解析混合源码 | 每加一条规则一提交 |
| Sprint 2 | 桥接：Py→C++ 绑定生成 + g++ 编译 | Python 能调 C++ add() | 每加一种类型编组一提交 |
| Sprint 3 | 桥接：C++→Py embed + 运行时 | C++ 能调 Python 函数 | 每类 GIL/异常场景一提交 |
| Sprint 4 | C++ 模式兼容：cin/cout/声明 | 能跑纯 C++ 模式 | 每语法特性一提交 |
| Sprint 5 | 错误处理 + 测试补齐 + 文档 | v0.1 可发布 | 每类错误码一提交 |

**每个 Sprint 拆成 10～20 个小提交**，严禁整 Sprint 一次性提交。

---

## 17. 风险与开放问题

| 风险 / 问题 | 影响 | 应对思路 |
|---|---|---|
| pybind11 无法自动绑定复杂 C++ 特性 | 部分 C++ 代码不可直接混用 | 明确不支持清单 + 手动绑定逃生舱 |
| GIL 处理不当导致死锁 / 性能问题 | 运行时不稳定 | 自动生成 GIL 管理代码 + 专项测试 |
| C++ 与 Python 异常语义差异 | 错误丢失或误传 | 统一的异常映射约定（8.6） |
| 嵌入块语法与原生语言语法冲突 | 解析歧义 | 用明确分隔符 `'''`，前端模式切换 |
| 编译产物跨平台（.so / .pyd / .dylib） | 发布复杂 | 后端抽象平台差异，CI 多平台构建 |
| 混合代码调试困难 | 开发体验差 | source map + 生成代码可读 |
| 社区接受度 | 项目价值存疑 | 先做可用 MVP，用 demo 验证需求 |

**待评审决策**：

1. 混合语法用 `cpp '''...'''` 字符串块，还是 `cpp { ... }` 花括号块？（当前倾向前者，避免与 C++ 花括号冲突）
2. 是否支持在 C++ 嵌入块里直接 `import` Python 模块（`from py import numpy`）？
3. 桥接层是否要在 v1 引入 pybind11 之外的后端（如 cffi 提性能）？
4. `.hyproj` 是否需要 lock 文件锁定依赖版本？

---

## 18. 附录

### 18.1 术语表

见 [第 4 节](#4-核心概念与术语)。

### 18.2 参考资源

- pybind11 文档：<https://pybind11.readthedocs.io/>
- Lark 解析库文档：<https://www.lark-parser.org/>
- Python `ast` 模块文档：<https://docs.python.org/3/library/ast.html>
- Python C API / embed 文档：<https://docs.python.org/3/c-api/>
- Conventional Commits 规范：<https://www.conventionalcommits.org/>

### 18.3 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-19 | 初稿：cin/cout 语法糖转译方案 |
| v0.2 | 2026-12-19 | 升级为 g++×Python 双引擎缝合系统，新增混合模式、桥接层、双向嵌入 |

---

> **再次强调：开发过程中请务必小步提交。每一个可独立验证的最小改动，都是一次提交。**
