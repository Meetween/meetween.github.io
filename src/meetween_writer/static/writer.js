"use strict";
const $ = (id) => document.getElementById(id);
const secret = document.querySelector('meta[name="writer-session"]').content;
let draft = null,
  loading = false,
  saveTimer = null,
  saveQueue = Promise.resolve(),
  connected = false,
  busy = false,
  uploading = false,
  writeRevision = 0,
  savedRevision = 0,
  authTimer = null,
  authRunning = false,
  testMode = false,
  siteAddress = "";
const editor = new Quill("#body", {
  theme: "snow",
  formats: ["header", "bold", "italic", "link", "list"],
  modules: {
    toolbar: [
      [{ header: [2, 3, false] }],
      ["bold", "italic", "link"],
      [{ list: "ordered" }, { list: "bullet" }],
      ["clean"],
    ],
  },
});
// Context: Writers often paste from Word or Google Docs.
// What it does: Map pasted heading levels and list styles to the two heading
// sizes and two list types that articles support.
// Purpose: Pasted text publishes instead of failing with a formatting error.
function normalizeDelta(delta) {
  return {
    ops: (delta.ops || []).map((op) => {
      if (!op.attributes) return op;
      const attributes = { ...op.attributes };
      if (attributes.header) attributes.header = attributes.header <= 2 ? 2 : 3;
      if (attributes.list && attributes.list !== "ordered")
        attributes.list = "bullet";
      return { ...op, attributes };
    }),
  };
}
editor.clipboard.addMatcher(Node.ELEMENT_NODE, (node, delta) => {
  delta.ops = normalizeDelta(delta).ops;
  return delta;
});
editor.root.setAttribute("aria-label", "Article text");
editor.root.setAttribute("role", "textbox");
editor.root.setAttribute("aria-multiline", "true");
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
}
async function api(path, options = {}) {
  const headers = { "X-Writer-Session": secret, ...options.headers };
  if (options.body && typeof options.body === "string")
    headers["Content-Type"] = "application/json";
  const response = await fetch("/api/" + path, { ...options, headers });
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : JSON.stringify(data.detail),
    );
  return data;
}
function action(fn) {
  return async (...args) => {
    try {
      await fn(...args);
    } catch (e) {
      notice(e.message, true);
    }
  };
}
function view(name) {
  for (const id of ["manage", "editor", "history"])
    $(id + "-view").hidden = id !== name;
}
function collect() {
  return {
    ...draft.article,
    title: $("title").value,
    description: $("description").value,
    image_alt: $("image-alt").value,
    tags: $("tags")
      .value.split(",")
      .map((x) => x.trim())
      .filter(Boolean),
    delta: normalizeDelta(editor.getContents()),
  };
}
function save() {
  if (!draft || loading) return saveQueue;
  clearTimeout(saveTimer);
  const key = draft.id,
    article = collect(),
    revision = writeRevision;
  saveQueue = saveQueue
    .catch(() => {})
    .then(async () => {
      let saved;
      try {
        saved = await api("drafts/" + key, {
          method: "PUT",
          body: JSON.stringify({ article }),
        });
      } catch (e) {
        if (draft && draft.id === key)
          $("saved").textContent = "Not saved: see the message above";
        throw e;
      }
      if (draft && draft.id === key) {
        draft.article = saved.article;
        savedRevision = Math.max(savedRevision, revision);
        $("saved").textContent =
          savedRevision === writeRevision
            ? "Saved on this computer · " + new Date().toLocaleTimeString()
            : "Saving…";
      }
    });
  return saveQueue;
}
function scheduleSave() {
  if (!draft || loading || busy) return;
  writeRevision += 1;
  $("saved").textContent = "Saving…";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => action(save)(), 650);
}
async function openDraft(value) {
  if (draft) await save();
  clearTimeout(saveTimer);
  loading = true;
  try {
    draft = value;
    writeRevision = savedRevision = 0;
    $("title").value = value.article.title;
    $("description").value = value.article.description;
    $("image-alt").value = value.article.image_alt;
    $("tags").value = value.article.tags.join(", ");
    editor.setContents(value.article.delta);
    $("image").value = "";
    showImage(value.image);
    $("remove").hidden = !Object.keys(value.baseline).length;
    $("editor-heading").textContent = Object.keys(value.baseline).length
      ? "Edit article"
      : "New article";
    $("saved").textContent = "Saved on this computer";
    view("editor");
  } finally {
    // A draft that fails to open must not leave saving switched off.
    loading = false;
  }
}
function showImage(data) {
  $("image-preview").hidden = !data;
  $("image-preview").src = data ? "data:image/webp;base64," + data : "";
}
const thumbnails = new Map();
function loadThumbnail(img, sha) {
  // Context: Published images never change for a given content hash.
  // What it does: Fetch each thumbnail once and reuse it across list refreshes.
  // Purpose: The article list appears quickly even with many articles.
  if (!thumbnails.has(sha))
    thumbnails.set(
      sha,
      fetch("/api/images/" + sha, { headers: { "X-Writer-Session": secret } })
        .then((r) => {
          if (!r.ok) throw new Error("Image unavailable");
          return r.blob();
        })
        .then((blob) => URL.createObjectURL(blob))
        .catch((e) => {
          thumbnails.delete(sha);
          throw e;
        }),
    );
  thumbnails
    .get(sha)
    .then((url) => (img.src = url))
    .catch(() => (img.hidden = true));
}
async function refresh() {
  const [drafts, articles] = await Promise.all([
    api("drafts"),
    api("articles"),
  ]);
  $("draft-list").replaceChildren();
  $("article-list").replaceChildren();
  if (!drafts.length) $("draft-list").append(node("p", "No local drafts yet."));
  if (!articles.length)
    $("article-list").append(
      node("p", "No published articles yet. Create the first update."),
    );
  for (const item of drafts) {
    const tile = node("div", undefined, "article-tile");
    tile.append(
      node("h3", item.article.title || "Untitled draft"),
      node("p", "Saved " + new Date(item.updated).toLocaleString()),
    );
    const b = node("button", "Open draft");
    b.onclick = action(() => openDraft(item));
    tile.append(b);
    $("draft-list").append(tile);
  }
  for (const item of articles) {
    const tile = node("div", undefined, "article-tile");
    if (item.broken) {
      tile.append(
        node("h3", item.article_id),
        node("p", item.message, "error"),
      );
      $("article-list").append(tile);
      continue;
    }
    if (item.image_sha) {
      const img = node("img");
      img.alt = item.image_alt;
      tile.append(img);
      // Load thumbnails in parallel after the list is visible.
      loadThumbnail(img, item.image_sha);
    }
    tile.append(
      node("h3", item.title),
      node("p", new Date(item.date).toLocaleDateString()),
    );
    const b = node("button", "Edit article");
    b.onclick = action(async () =>
      openDraft(await api("articles/" + item.article_id)),
    );
    tile.append(b);
    $("article-list").append(tile);
  }
}
async function connection() {
  const status = await api("connection");
  connected = status.connected;
  authRunning = status.auth.running;
  testMode = Boolean(status.test);
  siteAddress = status.site || "";
  $("test-banner").hidden = !testMode;
  document.title = testMode ? "MEETWEEN Writer (TEST)" : "MEETWEEN Writer";
  $("confirm-note").textContent = testMode
    ? "This publishes to the test site (" +
      siteAddress +
      "). Test content is public too, so use placeholder material only."
    : "This publishes changes to the public website repository and starts deployment. Local drafts are not uploaded until you confirm.";
  $("onboarding").hidden = connected;
  $("workspace").hidden = !connected;
  $("connection").textContent = connected
    ? "Connected as " +
      status.login +
      (status.can_publish ? "" : " · Read access only")
    : "Not connected";
  $("repo-name").textContent = status.repository || "";
  $("auth-message").textContent = status.auth.message || status.message || "";
  const code = (!connected && status.auth.code) || "";
  $("auth-code").textContent = code;
  $("auth-code-box").hidden = !code;
  $("connect").disabled = status.auth.running;
  if (connected && !status.can_publish)
    notice("Ask a repository administrator to give your account write access.");
  if (status.warning) notice(status.warning, true);
  return connected;
}
function confirmAction(title, copy, label) {
  $("confirm-title").textContent = title;
  $("confirm-copy").textContent = copy;
  $("confirm-button").textContent = label;
  return new Promise((resolve) => {
    const dialog = $("confirm-dialog");
    dialog.returnValue = "cancel";
    dialog.addEventListener(
      "close",
      () => resolve(dialog.returnValue === "confirm"),
      { once: true },
    );
    dialog.showModal();
  });
}
async function jobs() {
  const items = await api("jobs");
  $("job-list").replaceChildren();
  if (!items.length) $("job-list").append(node("p", "No publications yet."));
  for (const item of items) {
    const box = node("div", undefined, "job");
    box.append(
      node("h2", item.action + " · " + item.article_id),
      node("p", item.status.toUpperCase() + " — " + item.message),
    );
    if (item.pr_url) {
      const a = node("a", "View GitHub request");
      a.href = item.pr_url;
      a.target = "_blank";
      a.rel = "noopener";
      box.append(a);
    }
    if (item.url) {
      const a = node("a", "Open live website");
      a.href = item.url;
      a.target = "_blank";
      a.rel = "noopener";
      box.append(a);
    }
    if (item.status === "failed") {
      const b = node("button", "Resume");
      b.onclick = action(async () => {
        await api("jobs/" + item.id + "/resume", { method: "POST" });
        await jobs();
      });
      box.append(b);
    }
    if (item.action === "remove" && item.status === "live") {
      const b = node("button", "Restore article");
      b.onclick = action(async () => {
        if (
          await confirmAction(
            "Restore this article?",
            item.article_id + " will be published again.",
            "Restore article",
          )
        ) {
          await api("jobs/" + item.id + "/restore", { method: "POST" });
          await jobs();
        }
      });
      box.append(b);
    }
    $("job-list").append(box);
  }
}
$("connect").onclick = action(async () => {
  if (authTimer) clearInterval(authTimer);
  await api("connect", { method: "POST" });
  $("connect").disabled = true;
  let polling = false;
  authTimer = setInterval(
    action(async () => {
      if (polling) return;
      polling = true;
      try {
        const online = await connection();
        if (online || !authRunning) {
          clearInterval(authTimer);
          authTimer = null;
          if (online) await refresh();
        }
      } finally {
        polling = false;
      }
    }),
    2500,
  );
});
$("copy-code").onclick = action(async () => {
  await navigator.clipboard.writeText($("auth-code").textContent);
  notice("Code copied. Paste it on the GitHub page.");
});
function requireAvailable() {
  if (busy || uploading)
    throw new Error("Wait for the current operation to finish.");
}
function setBusy(value) {
  busy = value;
  for (const element of document.querySelectorAll(
    "#article-form input, #article-form textarea, #article-form button, nav button",
  ))
    element.disabled = value;
  editor.enable(!value);
  $("publish").disabled = value || uploading;
  $("preview").disabled = value || uploading;
}
$("new").onclick = action(async () => {
  requireAvailable();
  await save();
  await openDraft(await api("drafts/new", { method: "POST" }));
});
$("manage").onclick = action(async () => {
  requireAvailable();
  await save();
  draft = null;
  view("manage");
  await refresh();
});
$("history").onclick = action(async () => {
  requireAvailable();
  await save();
  draft = null;
  view("history");
  await jobs();
});
$("refresh").onclick = action(refresh);
$("save").onclick = action(async () => {
  // Context: Changes are saved automatically, so a click often changes nothing
  // visible. Say clearly where the draft is, and that it is not online yet.
  await save();
  notice(
    "Draft saved on this computer. It is not on the website until you click " +
      "Publish article. Find it later under Manage articles → Local drafts.",
  );
});
for (const id of ["title", "description", "image-alt", "tags"])
  $(id).addEventListener("input", scheduleSave);
editor.on("text-change", scheduleSave);
$("image").onchange = action(async () => {
  if (!draft || !$("image").files[0]) return;
  const key = draft.id,
    file = $("image").files[0];
  if (uploading)
    throw new Error("Wait for the current image to finish processing.");
  uploading = true;
  $("publish").disabled = true;
  $("preview").disabled = true;
  try {
    await save();
    const result = await api("drafts/" + key + "/image", {
      method: "PUT",
      body: file,
      headers: { "Content-Type": "application/octet-stream" },
    });
    if (draft && draft.id === key) {
      draft.image = result.image;
      showImage(result.image);
      notice("Image ready.");
    }
  } finally {
    uploading = false;
    $("publish").disabled = busy;
    $("preview").disabled = busy;
  }
});
$("preview").onclick = action(async () => {
  await save();
  const article = collect();
  const result = await api("preview", {
    method: "POST",
    body: JSON.stringify({ article }),
  });
  const card = $("card-preview"),
    page = $("page-preview");
  card.replaceChildren();
  page.replaceChildren();
  if (draft.image) {
    const img = node("img");
    img.src = "data:image/webp;base64," + draft.image;
    img.alt = article.image_alt;
    card.append(img.cloneNode());
    page.append(node("h1", article.title), img);
  } else page.append(node("h1", article.title));
  card.append(node("h3", article.title), node("p", article.description));
  const tags = node("div", undefined, "tags");
  article.tags.forEach((t) => tags.append(node("span", t)));
  page.append(tags);
  const body = node("div");
  body.innerHTML = result.html;
  page.append(body);
  $("preview-dialog").showModal();
});
$("close-preview").onclick = () => $("preview-dialog").close();
$("article-form").onsubmit = action(async (event) => {
  event.preventDefault();
  requireAvailable();
  const key = draft.id;
  const title = $("title").value;
  setBusy(true);
  try {
    await save();
    if (
      !(await confirmAction(
        "Publish this article?",
        testMode
          ? "“" +
              title +
              "” will appear on the TEST site, not on www.meetween.eu."
          : "“" + title + "” will appear publicly in MEETWEEN Updates.",
        "Publish article",
      ))
    )
      return;
    await api("publish/" + key, { method: "POST" });
    draft = null;
    clearTimeout(saveTimer);
    view("history");
    await jobs();
    notice("Publication started. Follow its progress below.");
  } finally {
    setBusy(false);
  }
});
$("remove").onclick = action(async () => {
  requireAvailable();
  const key = draft.id;
  setBusy(true);
  try {
    await save();
    if (
      !(await confirmAction(
        "Remove this published article?",
        "“" +
          $("title").value +
          "” will disappear from the public website. It can be restored from publication history.",
        "Remove article",
      ))
    )
      return;
    await api("remove/" + key, { method: "POST" });
    draft = null;
    view("history");
    await jobs();
  } finally {
    setBusy(false);
  }
});
$("discard").onclick = action(async () => {
  requireAvailable();
  const key = draft.id;
  setBusy(true);
  try {
    if (
      !(await confirmAction(
        "Discard this local draft?",
        "Your unsent changes will be discarded. The published website will not change.",
        "Discard draft",
      ))
    )
      return;
    clearTimeout(saveTimer);
    await saveQueue.catch(() => {});
    await api("drafts/" + key, { method: "DELETE" });
    draft = null;
    view("manage");
    await refresh();
  } finally {
    setBusy(false);
  }
});
window.addEventListener("beforeunload", (event) => {
  if (draft && savedRevision < writeRevision) {
    event.preventDefault();
    event.returnValue = "";
  }
});
setInterval(
  action(async () => {
    if (connected && !$("history-view").hidden) await jobs();
  }),
  8000,
);
action(async () => {
  if (await connection()) await refresh();
})();
