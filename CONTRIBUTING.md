# Contributing / 参与贡献

Start with [the demo](README.md#try-it-offline). Pick a [roadmap](ROADMAP.md) item or report a reproducible issue with expected and observed behavior. Documentation fixes and synthetic fixtures are welcome.

Use a disposable development environment with Python 3.11 or 3.13. The tests use local loopback sockets. No modem or provider account is needed.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -B demo.py
python -B -m unittest discover -v
python -B tools/privacy_scan.py
git diff --check
```

Keep changes focused. Include a regression test and update affected documentation. Describe any permissions, network activity and rollback steps. Label simulated and hardware observations separately. Follow the [code of conduct](CODE_OF_CONDUCT.md).

请用虚构输入复现，提交时写明测试环境、预期、实际结果及回滚步骤。禁止提交真实号码、录音、验证码、密钥、生产配置或原始日志。安全问题请遵循 [SECURITY.md](SECURITY.md)，不要公开敏感细节。
