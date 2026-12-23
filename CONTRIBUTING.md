# 参与 AnkiAuto

感谢愿意改进 AnkiAuto。提交前请先看下面几条，尤其是隐私与素材边界。

## 开发与测试

- 运行程序只需要 Python 3.10+，不依赖第三方包；从源码目录可直接运行
  `python -m ankiauto --version` 或 `ankiauto.cmd build ...`。
- 开发测试需要 `pytest`。在仓库根目录运行：

  ```text
  python -m pytest -q
  ```

- 离线测试不访问真实模型，也不应要求 API 密钥。新增功能请附不联网的回归测试；
  涉及模型提示词时说明预期输出格式，并覆盖程序端的确定性校验。
- 运行时代码以仅用标准库为默认；新增第三方依赖前先讨论必要性与许可证。
  `vendor/` 下随附的第三方代码必须同时带上其许可证，并更新
  `THIRD_PARTY_NOTICES.md`。

## 绝不能提交的内容

公开仓库不接收任何个人或未获授权的学习资料：

- 真实教材、题库、PDF、上传附件及其 Markdown 提取结果；
- 由私人材料生成的 `.apkg` / `.csv`、`.ankiauto/` 缓存与任务输出；
- `ankiauto.toml`、`%APPDATA%\ankiauto\config.toml`、`.env`、`key.clixml` 或任何 API 密钥；
- 含本机用户名、绝对路径、账号或 Token 的日志、截图与测试夹具。

测试里需要密钥形态的字符串时只用明显的假值（例如 `tests/test_web.py` 中的回归
占位值）。提交前请检查 `git status`，不要使用 `git add -f` 绕过 `.gitignore`。

## 修改建议

- 一个 PR 聚焦一个问题，说明用户可见行为与测试方式。
- 不要手工修改缓存格式或产品版本：`src/ankiauto/version.py` 管理 CLI/Web/Core/API
  标识，`src/ankiauto/cache.py` 的 `CACHE_VERSION` 仅在缓存语义变化时调整。
- 涉及界面、提示词或校验规则的改动，请同步更新 `README.md` 或 `CHANGELOG.md`。
- 讨论行为边界时优先给出可复现的输入、预期结果和实际结果；不要粘贴真实密钥或私人材料。
