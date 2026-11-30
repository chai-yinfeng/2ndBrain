# 0032 — 本机知识整理可使用 ChatGPT 套餐

状态：已接受。

用户需要保留已经运行的 DeepSeek，同时可以显式选择自己的 ChatGPT 套餐进行材料整理。账号登录、授权使用套餐、选定整理后端是可分别验证的动作。

- 使用 OpenAI 官方 Sign in with ChatGPT。由用户在系统浏览器授权，本机临时回调监听固定的 loopback 路径，验证一次性 state、PKCE、OIDC nonce、ID token 签名、签发方和客户端身份。新增 PyJWT 的 crypto 扩展以使用维护中的 JWT 与 RSA 签名验证实现。
- 使用独立客户端注册和账号凭据，刷新时在本机通过文件锁串行更新。凭据文件以 owner-only 权限写入，与运行时 env 路径绑定，排除于工作区备份和 Git。断开连接时尝试远程撤销；撤销未确认时显示提示。
- 通过已授权账号可用的模型目录选定模型。Responses 调用使用流式响应、`store: false`，仅将正常完成并通过现有 schema 校验的结果交给知识整理。套餐请求记 token 用量，额度限制由提供方执行；请求失败保留材料，也不自动切到按量计费的后端。
- 初期范围是本机 Web 的添加并整理、单份材料整理与批量已读整理。原后端继续处理 CLI、定时任务、知识同步和其他辅助功能。新部署到远程环境前重新评估官方接入资格和凭据边界。

[官方注册与登录流程](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [Responses 预览限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
