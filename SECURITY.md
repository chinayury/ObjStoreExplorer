# 安全策略

## 支持版本

仅对最新 Release 提供安全修复。请先升级到最新版本，再复现问题。

## 私下报告漏洞

请勿在公开 Issue 中提交安全漏洞、凭据或用户数据。

优先使用 GitHub 私有漏洞报告：

https://github.com/chinayury/ObjStoreExplorer/security/advisories/new

如果该入口不可用，请通过项目官网公布的联系方式私下联系维护者。

报告请包含：

- 受影响版本
- 复现步骤
- 预期行为与实际行为
- 可能影响
- 已脱敏的日志或截图

## 请勿包含

- Access Key / Secret Key
- 会话 Cookie 或 Token
- 真实 Endpoint、Bucket 名称和对象内容
- 未脱敏的数据库、日志或备份文件

## 安全设计要点

- 本地与 Web 凭据加密存储
- Web 会话服务端吊销
- 下载与预览资源边界
- Docker 非 root、只读根、最小能力集
- 依赖版本上界与 CVE 审计

感谢你帮助 ObjStoreExplorer 保持安全。
