# 官网（静态站，零构建）

`site/` 是 se-agent-py 官网与教程文档，纯静态 HTML/CSS/JS，无任何构建步骤。

- `index.html`：官网首页（愿景 / 框架能力 / 对比 / 最佳用法 / 快速开始）
- `docs.html`：教程文档页——运行时加载仓库 `docs/*.md` 渲染（与文档**单一来源同步**，改文档即改官网）
- `assets/style.css`：全站样式（与 TS 版 se-agent 同一家族视觉）
- `assets/main.js`：复制按钮 / 入场动画
- `assets/docs.js`：markdown 拉取、marked 渲染、代码块包装、相对链接改写、scrollspy

## 本地预览

```bash
# 从仓库根目录起服务（docs.html 会回退到 ../docs/*.md，无需拷贝）
python3 -m http.server 4173
# 浏览器打开 http://localhost:4173/site/index.html
```

注意：docs.html 需经 http 访问（直接双击 file:// 会因 CORS 加载不到 markdown）。
GitHub Pages 部署时，workflow 会先把 `docs/` 拷为 `site/docs-md/` 再发布——
本地若想以 site/ 为根预览，先执行 `cp -r ../docs site/docs-md`。

## 托管到 GitHub Pages

1. 把仓库推到 GitHub（默认分支 main）。
2. 仓库 Settings → Pages → Source 选择 **GitHub Actions**。
3. 完成——`.github/workflows/pages.yml` 会在每次 push 到 main 时自动部署 `site/`。
4. 访问 `https://<用户名>.github.io/<仓库名>/`。

注意：页面里的 GitHub 链接已指向实际仓库 `https://github.com/hcglee/se-agent-py`，
换仓库时全局替换（index.html / docs.html / assets/docs.js 内多处）。
