/* se-agent-py 文档页脚本：运行时加载 ../docs/*.md → marked 渲染 →
   代码块包装（复用 .codeblock / 复制按钮）→ 相对链接改写 → 滚动定位 */
(function () {
  const REPO = "https://github.com/hcglee/se-agent-py";
  const CHAPTERS = Array.from(document.querySelectorAll("article.chap[data-src]"));
  const note = document.getElementById("load-note");
  // 内容基址：GitHub Pages 部署时 workflow 会把 docs/ 拷为 site/docs-md/；
  // 本地从仓库根起服务时 ../docs/ 直接可达——两个基址依次回退
  const BASES = ["docs-md/", "../docs/"];

  // 文件名 → 章节锚点（md 内相对链接跳转用）
  const byFile = {};
  CHAPTERS.forEach((a) => {
    byFile[a.dataset.src.split("/").pop().replace(/\.md$/, "")] = a.id;
  });

  function rewriteLinks(container, baseDir) {
    container.querySelectorAll("a[href]").forEach((a) => {
      const href = a.getAttribute("href") || "";
      if (/^(https?:|mailto:|#|data:)/.test(href)) return;
      if (href.endsWith(".md")) {
        const name = href.split("/").pop().replace(/\.md$/, "");
        if (byFile[name]) {
          a.setAttribute("href", "#" + byFile[name]);
          return;
        }
        a.setAttribute("href", `${REPO}/blob/main/${baseDir}${href}`);
        a.setAttribute("target", "_blank");
        a.setAttribute("rel", "noopener");
        return;
      }
      if (/\.(py|json|yml|toml|txt)$/.test(href)) {
        a.setAttribute("href", `${REPO}/blob/main/${baseDir}${href}`);
        a.setAttribute("target", "_blank");
        a.setAttribute("rel", "noopener");
      }
    });
  }

  function decorate(article) {
    // <pre><code> → .codeblock + 头部 + 复制按钮（复用现有深色样式）
    article.querySelectorAll("pre > code").forEach((code) => {
      const pre = code.parentElement;
      const box = document.createElement("div");
      box.className = "codeblock";
      const head = document.createElement("div");
      head.className = "cb-head";
      const lang = (code.className.match(/language-([\w-]+)/) || [])[1] || "python";
      head.innerHTML = `<span>${lang}</span><button class="copy">复制</button>`;
      pre.replaceWith(box);
      box.appendChild(head);
      box.appendChild(pre);
    });
    // 行内 code → code.inline
    article.querySelectorAll("code").forEach((c) => {
      if (!c.closest("pre")) c.classList.add("inline");
    });
    // h2/h3 加锚点 id（目录跳转）
    article.querySelectorAll("h2, h3").forEach((h, i) => {
      h.id = article.id + "-h" + i;
    });
  }

  async function load() {
    if (typeof marked === "undefined") {
      note.textContent = "markdown 渲染库（marked）加载失败——请检查网络后刷新。";
      return;
    }
    marked.setOptions({ gfm: true, breaks: false });
    let ok = 0;
    await Promise.all(
      CHAPTERS.map(async (article) => {
        const name = article.dataset.src.split("/").pop();
        let md = null, usedBase = null, err = null;
        for (const base of BASES) {
          try {
            const r = await fetch(base + name);
            if (!r.ok) throw new Error(r.status);
            md = await r.text();
            usedBase = base;
            break;
          } catch (e) {
            err = e;
          }
        }
        if (md == null) {
          article.innerHTML =
            `<p class="doc-load-note">本章（${name}）加载失败：${err}。` +
            `请从仓库根目录预览（<code>python3 -m http.server 4173</code> 后访问 /site/），` +
            `或直接到 <a href="${REPO}/blob/main/docs/${name}" target="_blank" rel="noopener">GitHub 阅读源文档</a>。</p>`;
          return;
        }
        article.innerHTML = marked.parse(md);
        decorate(article);
        rewriteLinks(article, "docs/");
        ok++;
      })
    );
    note.textContent = ok === CHAPTERS.length
      ? `已加载 ${ok}/${CHAPTERS.length} 章（内容与仓库 docs/*.md 实时同步）。`
      : `已加载 ${ok}/${CHAPTERS.length} 章，其余章节加载失败（见各章提示）。`;
    // 文档页 scrollspy：渲染完成后重建
    const links = Array.from(document.querySelectorAll(".doc-side a.ch"));
    const targets = links
      .map((a) => document.querySelector(a.getAttribute("href")))
      .filter(Boolean);
    const spy = new IntersectionObserver(
      (es) => {
        es.forEach((e) => {
          if (!e.isIntersecting) return;
          links.forEach((l) =>
            l.classList.toggle("active", l.getAttribute("href") === "#" + e.target.id)
          );
        });
      },
      { rootMargin: "-15% 0px -65% 0px" }
    );
    targets.forEach((t) => spy.observe(t));
    // 复制按钮绑定（动态生成的代码块）
    document.querySelectorAll(".codeblock .copy").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pre = btn.closest(".codeblock")?.querySelector("pre");
        if (!pre) return;
        navigator.clipboard?.writeText(pre.innerText).then(() => {
          const old = btn.textContent;
          btn.textContent = "已复制 ✓";
          setTimeout(() => (btn.textContent = old), 1400);
        });
      });
    });
    // 带 hash 进入：等渲染完成后跳到对应章节
    if (location.hash) {
      const t = document.querySelector(location.hash);
      if (t) setTimeout(() => t.scrollIntoView(), 60);
    }
  }

  load();
})();
