# 贡献指南

感谢你愿意为 ObjStoreExplorer 做出贡献。本项目欢迎代码、文档、测试、设计、问题反馈和翻译贡献。

## 开发环境

- Python 3.13+
- Git
- 桌面开发需要含 tkinter 的 Python；Web 开发需要 Docker 或本地 FastAPI 运行环境

```bash
python -m venv .venv
# Windows
.\.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

python -m pip install -r requirements-dev.txt
python -m pip install -e .
```

## 运行测试

```bash
python -m pytest -q
```

提交前请确保：

- 新增功能有对应测试
- 修复缺陷有回归测试
- 正常、边界和异常场景均已覆盖
- 文档与代码保持一致

## 构建

```bash
python build.py
```

构建输出位于 `dist/`。不要提交 `dist/`、`build/`、`data/`、日志和本地配置。

## 提交规范

使用 Conventional Commits：

- `feat:` 新增用户可见功能
- `fix:` 修复缺陷
- `docs:` 文档变更
- `refactor:` 不改变行为的重构
- `test:` 测试变更
- `chore:` 构建或工程配置

提交信息只描述变更本身，不填写内部流程或临时任务信息。

## Pull Request  checklist

- [ ] 已阅读并遵守行为准则
- [ ] 已补充或更新测试
- [ ] 已运行完整 pytest
- [ ] 已更新相关文档
- [ ] 未提交密钥、日志、本地配置和构建产物
- [ ] 变更范围清晰，无无关文件

## 文档贡献

文档位于 `docs/`。修改文档时请：

- 保持中文表达准确、简洁
- 核对相对链接和图片路径
- 不提交真实 Endpoint、AK/SK、Bucket 名称和用户信息
- 截图使用演示数据

## 安全问题

请勿在公开 Issue 中提交安全漏洞或凭据。请按照 [SECURITY.md](SECURITY.md) 私下报告。
