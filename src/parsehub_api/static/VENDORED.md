# 前端静态资源说明

发现页（`/`）、解析页（`/parse`）与管理台（`/admin`）都是独立静态资源，由 `parsehub_api` 以严格
CSP（禁止内联脚本与第三方源）交付。`web.py` / `admin.py` 只负责把对应 HTML 读出来返回，
其余资源通过 `/static` 挂载。

## 文件职责

| 文件 | 作用 |
|------|------|
| `index.html` / `app.js` | 用户解析页：API Key、解析、媒体网格、画质切换、下载/打包 |
| `admin.html` / `admin.js` | 管理台：API Key 管理、平台 Cookie/代理配置 |
| `theme.css` / `theme.js` | 共享流体背景、操作动效与主题切换 |
| `feedback.js` | 页面提示、弹窗内反馈和剪贴板结果 |
| `aurora.js` | Canvas 实时渲染的极光背景（供 LiquidGlass 采样折射） |
| `glass.js` | WebGL LiquidGlass 的渐进增强引导；不满足条件时静默回退到 CSS |
| `liquidglass.js` | 见下方「第三方依赖」 |

默认背景使用 CSS。URL 带 `?glass=1` 时可启用桌面 WebGL 折射。
降级条件（`glass.js`）：移动端（<760px）、`prefers-reduced-motion`、无 WebGL、
初始化超时（10s），或 URL 带 `?noglass=1`。任何一种都回退到 `theme.css` 的 CSS 毛玻璃，
功能完全一致。

## 第三方依赖：liquidglass.js

- 来源：[ybouane/liquidglass](https://github.com/ybouane/liquidglass)（MIT 许可）
- 版本：`@ybouane/liquidglass` v1.0.3
- 构建方式：上游 `npm install && npm run build` 产出的 `dist/index.js`（esbuild 打包，
  已内联 `html-to-image` 依赖），复制到此目录为 `liquidglass.js`。

### 本地补丁

已对打包产物打过以下补丁，`git diff` 或搜索注释 `ParseHub patch` 可定位：

- `createImage()`：上游 `img.decode()` 之后接一个裸 `requestAnimationFrame`，两者都可能
  永久挂起（某些 Chromium 对大 foreignObject SVG 的 `decode()`；隐藏标签页里 rAF 不触发）。
  补丁把 `decode()` 当作尽力而为的提示并加 300ms 超时兜底，rAF 也加 setTimeout 回退。

- 渲染器支持通过 `start(signal)` 取消初始化。窗口尺寸或动效偏好改变时，页面同步清理旧实例，初始化失败和销毁时释放 WebGL 上下文。

### 升级步骤

1. `npm install @ybouane/liquidglass@<新版本> && npm run build`
2. 用新的 `dist/index.js` 覆盖 `liquidglass.js`
3. 重新应用上述补丁（如上游尚未修复）
4. 更新本文件的版本号，并在浏览器里验证两个页面的玻璃渲染与降级路径

## 同源接口文档

`api-docs/` 中的 Swagger UI 来自 npm 的 `swagger-ui-dist@5.36.0`，ReDoc 来自 `redoc@2.5.4`。运行时只加载本站静态路径，验证器关闭。许可证、NOTICE 和 bundle 第三方许可随文件一并分发。
