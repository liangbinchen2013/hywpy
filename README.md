# hywpy

Python 增强版（hywpy）：在标准 Python 之上提供更顺手的工具与体验。

> 项目处于早期搭建阶段，核心增强能力将在后续迭代中逐步加入。

## 环境要求

- Python 3.10+
- Git

## 快速开始

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

```bash
hywpy --version
hywpy info
python -m hywpy info
```

## 项目结构

```
hywpy/
├── pyproject.toml      # 打包、依赖与工具配置
├── src/hywpy/          # 源码（src 布局）
│   ├── __init__.py     # 版本号
│   ├── __main__.py     # python -m hywpy 入口
│   ├── cli.py          # 命令行接口
│   └── py.typed        # 类型标记
└── tests/              # 测试
```

## 开发

```bash
ruff check .
ruff format .
pytest
```

构建分发包：

```bash
python -m build
```

产物位于 `dist/`。

## 提交约定

使用 Conventional Commits 风格，小步提交：

- `feat:` 新功能
- `fix:` 修复
- `test:` 测试
- `docs:` 文档
- `build:` 构建与依赖
- `chore:` 杂项
- `style:` 格式调整
