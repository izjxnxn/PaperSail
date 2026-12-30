const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path").win32;

const token = "a".repeat(43);
const work = "C:\\app\\work";
const markdown = path.join(work, "PARENT01", "MD_Liu 等_Title.md");
const linked = path.join("C:\\out", "MD_Liu 等_Title.md");
const summary = path.join(work, "summaries", "PARENT01", "SUM_Liu 等_Title.md");
const bilingual = path.join(work, "translations", "PARENT01", "out", "双语_Liu 等_Title.pdf");
const mono = path.join(work, "translations", "PARENT01", "out", "译文_Liu 等_Title.pdf");
const disguised = path.join(work, "translations", "PARENT01", "out", "双语_Liu 等_Title.md.exe");
const existingFiles = new Set([markdown, linked, summary, bilingual, mono, disguised, path.join(work, "PARENT02", "MD_x.md")]);
const notes = [];
const trashedIds = [];
let nextID = 100;
const items = new Map();
function attachment(key, parentID, filePath, type = "text/markdown") {
    const value = { id: nextID++, key, parentID, deleted: false, attachmentContentType: type,
        get attachmentFilename() { return path.basename(filePath); }, isAttachment: () => true, isNote: () => false,
        isRegularItem: () => false, getFilePathAsync: async () => filePath, saved: 0,
        async saveTx() { this.saved++; } };
    items.set(value.id, value);
    return value;
}
function regular(key) {
    const value = { id: nextID++, key, deleted: false, isRegularItem: () => true, isAttachment: () => false,
        getAttachments: () => [...items.values()].filter(i => i.parentID === value.id).map(i => i.id) };
    items.set(value.id, value);
    return value;
}
const parent = regular("PARENT01");
attachment("PDFKEY01", parent.id, "C:\\Zotero\\storage\\PDFKEY01\\a.pdf", "application/pdf");
const second = regular("PARENT02");
const legacy = attachment("LEGACY02", second.id, "C:\\old\\full.md");
const calls = [];
let observer;
const context = {
    PathUtils: { join: path.join }, IOUtils: { readJSON: async () => ({ token, allowed_roots: [work, "C:\\out\\"] }) },
    Services: { env: { get: () => "C:\\app" } },
    Zotero: {
        isWin: true, version: "9.0.6", DataDirectory: { dir: "C:\\Zotero" }, debug() {}, logError() {},
        Notifier: { registerObserver(value) { observer = value; return "observer"; }, unregisterObserver() {} },
        Item: class { constructor(type) { this.type = type; this.key = "NOTE0001"; }
            setNote(value) { this.html = value; } async saveTx() { notes.push(this); } },
        Server: { Endpoints: {} }, Libraries: { userLibraryID: 1, get: () => ({ editable: true }) },
        File: { pathToFile(value) {
            if (typeof value !== "string" || !path.isAbsolute(value)) throw new Error("absolute path required");
            return { path: value, normalize() { this.path = path.normalize(this.path); },
                exists() { return existingFiles.has(this.path); }, isFile: () => true,
                get leafName() { return path.basename(this.path); } };
        } },
        Items: {
            getByLibraryAndKeyAsync: async (_, key) => [...items.values()].find(i => i.key === key) || null,
            getAsync: async id => items.get(id),
            async trashTx(ids) { for (const id of ids) items.get(id).deleted = true; trashedIds.push(...ids); },
        },
        Attachments: {
            LINK_MODE_LINKED_URL: 3,
            getFileBaseNameFromItem(item, options) {
                assert.equal(options.formatString, '{{ firstCreator suffix="_" }}{{ title truncate="100" }}');
                return "Liu 等_Title " + item.key;
            },
            async importFromFile(options) { calls.push(["import", options]); return attachment("NEWMD" + String(calls.length).padStart(3,"0"), options.parentItemID, "C:\\Zotero\\storage\\X\\" + path.basename(options.file), options.contentType); },
            async linkFromFile(options) { calls.push(["link", options]); return attachment("NEWMD" + String(calls.length).padStart(3,"0"), options.parentItemID, options.file, options.contentType); },
        },
    },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(require("node:path").join(__dirname, "../bridge/bridge.js"), "utf8"), context);
const bridge = context.MineruBridge;
const request = (data, extra = {}) => ({ data, headers: { "x-mineru-bridge-token": token, ...extra } });
const body = result => JSON.parse(result[2]);
const attach = { op: "attach", parent_key: "PARENT01", file: markdown, mode: "import", title: "MD_Liu 等_Title" };

(async () => {
    bridge.start();
    assert(context.Zotero.Server.Endpoints["/mineru-bridge/v1"]);
    let result = await bridge.handle(request({ op: "status" }));
    assert.equal(result[0], 200);
    assert.equal(body(result).protocol, 5);
    const manifest = JSON.parse(fs.readFileSync(require("node:path").join(__dirname, "../bridge/manifest.json"), "utf8"));
    assert.equal(body(result).version, manifest.version);
    assert.equal(manifest.applications.zotero.id, "mineru-bridge@local.zotero");
    assert.equal(manifest.applications.zotero.strict_max_version, "11.*");
    assert.equal(bridge.isMarkdownFile({attachmentLinkMode: 3, attachmentContentType: "text/markdown"}), false);
    assert.equal(bridge.isTranslation({attachmentLinkMode: 3, attachmentContentType: "application/pdf",
        attachmentFilename: "双语_test.pdf"}, "双语_"), false);
    assert.equal(manifest.applications.zotero.update_url,
        "https://github.com/izjxnxn/PaperSail/releases/latest/download/updates.json");
    observer.notify();
    assert.equal(bridge.revision, 1);
    result = await bridge.handle({ data: { op: "status" }, headers: { get: name => name.toLowerCase() === "x-mineru-bridge-token" ? token : null } });
    assert.equal(result[0], 200);
    assert.equal((await bridge.handle(request({ op: "status" }, { "x-mineru-bridge-token": "wrong" })))[0], 403);
    assert.equal((await bridge.handle(request({ op: "status" }, { origin: "https://untrusted.example" })))[0], 403);
    assert.equal((await bridge.handle(request({ op: "eval", code: "throw 1" })))[0], 400);

    result = await bridge.handle(request({ op: "names", keys: ["PARENT01", "PDFKEY01"] }));
    assert.deepEqual(body(result).names, { PARENT01: "Liu 等_Title PARENT01" });
    assert.equal((await bridge.handle(request({ op: "names", keys: ["bad key"] })))[0], 400);

    assert.equal((await bridge.handle(request({ ...attach, parent_key: "MISSING1" })))[0], 400);
    assert.equal((await bridge.handle(request({ ...attach, file: "C:\\outside\\MD_a.md" })))[0], 400);
    assert.equal((await bridge.handle(request({ ...attach, file: "C:\\app\\workevil\\MD_a.md" })))[0], 400);
    assert.equal((await bridge.handle(request({ ...attach, mode: "copy" })))[0], 400);

    assert.equal((await bridge.handle(request({ ...attach, source_key: "MISSING1" })))[0], 400);
    assert.equal((await bridge.handle(request({ ...attach, source_key: "LEGACY02" })))[0], 400);
    assert.equal((await bridge.handle(request({ ...attach, replace_key: "MISSING1" })))[0], 400);
    attach.source_key = "PDFKEY01";
    // Concurrent duplicate requests create one attachment; later ones see the Markdown and skip.
    const results = await Promise.all([bridge.handle(request(attach)), bridge.handle(request(attach))]);
    assert(results.every(r => r[0] === 200));
    assert.equal(calls.length, 1);
    assert.equal(calls[0][0], "import");
    assert.equal(calls[0][1].contentType, "text/markdown");
    assert.equal(body(results[0]).skipped, false);
    assert.equal(body(results[1]).skipped, true);
    assert.equal(body(results[1]).reason, "existing");
    assert.equal(body(results[0]).key, body(results[1]).key);

    // A paper that already has any Markdown attachment never gets a second one.
    result = await bridge.handle(request({ ...attach, file: linked, mode: "link" }));
    assert.equal(body(result).skipped, true);
    assert.equal(calls.length, 1);

    // An AI summary card is attached beside the Markdown (it is not "a second Markdown"), with an optional note.
    const summaryRequest = { ...attach, kind: "summary", file: summary, title: "SUM_Liu 等_Title", note_html: "<h1>卡片</h1>" };
    summaryRequest.markdown_key = body(results[0]).key;
    assert.equal((await bridge.handle(request({ ...summaryRequest, markdown_key: "LEGACY02" })))[0], 400);
    assert.equal((await bridge.handle(request({ ...summaryRequest, source_key: "MISSING1" })))[0], 400);
    // A failed note write must not leave a live card that makes retry skip the note.
    const saveNote = context.Zotero.Item.prototype.saveTx;
    context.Zotero.Item.prototype.saveTx = async () => { throw new Error("note write failed"); };
    assert.equal((await bridge.handle(request(summaryRequest)))[0], 400);
    assert.equal([...items.values()].filter(i => !i.deleted && i.parentID === parent.id && bridge.isSummary(i)).length, 0);
    assert.equal(notes.length, 0);
    context.Zotero.Item.prototype.saveTx = saveNote;
    result = await bridge.handle(request(summaryRequest));
    assert.equal(body(result).skipped, false);
    assert.equal(body(result).note_key, "NOTE0001");
    assert.equal(notes.length, 1);
    assert.equal(notes[0].parentID, parent.id);
    assert.equal(notes[0].html, "<h1>卡片</h1>");
    result = await bridge.handle(request(summaryRequest));
    assert.equal(body(result).skipped, true, "a second summary card is never added");
    assert.equal(notes.length, 1);
    assert.equal((await bridge.handle(request({ ...summaryRequest, kind: "other" })))[0], 400);

    // Replacement checks both files immediately before retiring the original.
    const old = [...items.values()].find(i => i.parentID === parent.id && !i.deleted && bridge.isSummary(i));
    const oldDigest = "a".repeat(64), newDigest = "b".repeat(64);
    const refresh = {...summaryRequest, replace_key:old.key, note_html:"", expected_summary_sha256:oldDigest,
        candidate_sha256:newDigest};
    assert.equal(body(await bridge.handle(request({op:"status"}))).summary_refresh, true);
    const savedHash = bridge.summaryDigest;
    bridge.summaryDigest = async () => newDigest;
    assert.equal((await bridge.handle(request(refresh)))[0], 400);
    assert.equal(old.deleted, false);
    let reads = 0;
    bridge.summaryDigest = async () => (++reads === 1 ? oldDigest : "c".repeat(64));
    assert.equal((await bridge.handle(request(refresh)))[0], 400);
    assert.equal(old.deleted, false);
    reads = 0;
    bridge.summaryDigest = async () => (++reads === 1 || reads === 3 ? oldDigest : newDigest);
    result = await bridge.handle(request(refresh));
    assert.equal(body(result).replaced, old.key);
    assert.equal(old.deleted, true);
    assert.equal(notes.length, 1);
    assert.equal([...items.values()].filter(i => !i.deleted && i.parentID === parent.id && bridge.isSummary(i)).length, 1);
    bridge.summaryDigest = savedHash;
    assert.equal(trashedIds.at(-1), old.id);
    assert.equal(trashedIds.length, 2); // failed candidate and superseded original
    trashedIds.length = 0;

    // Bilingual PDFs: only 双语_/译文_ PDF files, stored as PDFs, one of each per paper.
    const translation = { ...attach, kind: "translation", file: bilingual, title: "双语_Liu 等_Title" };
    assert.equal((await bridge.handle(request({ ...translation, file: disguised })))[0], 400);
    assert.equal((await bridge.handle(request({ ...translation, file: markdown })))[0], 400);
    result = await bridge.handle(request(translation));
    assert.equal(body(result).skipped, false);
    const pdfCall = calls[calls.length - 1];
    assert.equal(pdfCall[1].contentType, "application/pdf");
    assert.equal(pdfCall[1].charset, undefined);
    result = await bridge.handle(request({ ...translation, file: mono, title: "译文_Liu 等_Title" }));
    assert.equal(body(result).skipped, false, "the translation-only PDF is not a second bilingual PDF");
    result = await bridge.handle(request(translation));
    assert.equal(body(result).skipped, true, "a second bilingual PDF is never added");
    result = await bridge.handle(request({ ...attach }));
    assert.equal(body(result).skipped, true, "a bilingual PDF does not count as the paper's Markdown, which already exists");

    // Upgrading replaces the old folder-based result and moves it to the trash.
    result = await bridge.handle(request({ ...attach, source_key: "", parent_key: "PARENT02", file: path.join(work, "PARENT02", "MD_x.md"), replace_key: "LEGACY02" }));
    assert.equal(result[0], 200);
    assert.equal(body(result).replaced, "LEGACY02");
    assert.equal(legacy.deleted, true);
    assert.equal(legacy.saved, 1);

    // Trash: only a paper's own attachments/notes, never the paper or another item's files.
    const pdfOfFirst = [...items.values()].find(i => i.key === "PDFKEY01");
    const third = regular("PARENT03");
    const linkRequest = { ...attach, source_key: "", parent_key: third.key, mode: "link", file: linked };
    const firstLink = body(await bridge.handle(request(linkRequest)));
    const secondLink = body(await bridge.handle(request(linkRequest)));
    assert.equal(secondLink.reason, "same_file");
    assert.equal(secondLink.key, firstLink.key);
    assert.equal(secondLink.path, linked);
    assert.equal((await bridge.handle(request({ op: "trash", parent_key: "PARENT02", keys: ["PDFKEY01"] })))[0], 400);
    assert.equal(pdfOfFirst.deleted, false);
    assert.equal((await bridge.handle(request({ op: "trash", parent_key: "PARENT01", keys: ["PARENT01"] })))[0], 400);
    assert.equal((await bridge.handle(request({ op: "trash", parent_key: "PARENT01", keys: ["bad"] })))[0], 400);
    result = await bridge.handle(request({ op: "trash", parent_key: "PARENT01", keys: ["PDFKEY01", "MISSING9"] }));
    assert.equal(result[0], 200);
    assert.deepEqual(body(result).trashed, ["PDFKEY01"]);
    assert.equal(pdfOfFirst.deleted, true);
    assert.deepEqual(trashedIds, [pdfOfFirst.id], "uses Zotero's own move-to-trash");

    const paired = regular("PAIRED01");
    attachment("SOURCE01", paired.id, markdown);
    const zh = path.join(work, "SUM_ZH_Title.md"), en = path.join(work, "SUM_EN_Title.md");
    existingFiles.add(zh);
    existingFiles.add(en);
    const previous = attachment("OLD00001", paired.id, summary);
    bridge.summaryDigest = async file => (file.includes("ZH_") ? "a" : file.includes("EN_") ? "b" : "c").repeat(64);
    const dual = { op:"attach", parent_key:paired.key, mode:"import", kind:"summary", markdown_key:"SOURCE01",
        summary_pair:[{file:zh, sha256:"a".repeat(64)}, {file:en, sha256:"b".repeat(64)}],
        previous:[{key:previous.key, sha256:"c".repeat(64)}]};
    const active = () => paired.getAttachments().map(id => items.get(id)).filter(i => !i.deleted && bridge.isSummary(i));
    assert.equal(body(await bridge.handle(request({op:"status"}))).summary_pair,true);
    assert.equal((await bridge.handle(request({...dual,previous:[]})))[0],400);
    existingFiles.delete(en);
    assert.equal((await bridge.handle(request(dual)))[0],400);
    assert.deepEqual(active().map(i => i.key), [previous.key]);
    existingFiles.add(en);
    const accepted = body(await bridge.handle(request(dual)));
    assert.equal(accepted.summaries.length,2);
    assert.equal(previous.deleted,true);
    assert.equal(active().length,2);
    assert.deepEqual(body(await bridge.handle(request(dual))).summaries,accepted.summaries);
    const replacement = {...dual, previous:accepted.summaries.map(c => ({key:c.key,sha256:c.sha256}))};
    assert.equal(body(await bridge.handle(request(replacement))).summaries.length,2);
    assert.equal(active().length,2);
    bridge.stop();
    assert.equal(context.Zotero.Server.Endpoints["/mineru-bridge/v1"], undefined);
    console.log("Bridge checks passed: auth, browser rejection, fixed operations, Zotero names, folder scope, skip existing Markdown, summary card + note, bilingual PDF kind, concurrent dedup, legacy replace, trash scope, lifecycle.");
})().catch(error => { console.error(error); process.exitCode = 1; });
