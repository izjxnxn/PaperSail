/* Fixed operations only: status, Zotero-style file names, validated Markdown/summary/bilingual-PDF attachment
   creation, and moving a paper's own attachments/notes to the Zotero trash. */
var MineruBridge = {
    PROTOCOL: 5,
    VERSION: "2.5.0",
    // Same pieces Zotero uses for PDF names ("作者 - 年份 - 标题"), joined as 作者_标题.
    NAME_TEMPLATE: '{{ firstCreator suffix="_" }}{{ title truncate="100" }}',
    revision: 0,
    boot: String(Date.now()) + "-" + Math.random().toString(36).slice(2),
    observer: null,
    writes: Promise.resolve(),

    start() {
        const state = this;
        this.observer = Zotero.Notifier.registerObserver({
            notify() { state.revision++; }
        }, ["item", "collection", "collection-item", "file"], "mineru-bridge");
        Zotero.Server.Endpoints["/mineru-bridge/v1"] = class {
            supportedMethods = ["POST"];
            supportedDataTypes = ["application/json"];
            permitBookmarklet = false;
            async init(request) {
                return state.handle(request);
            }
        };
        Zotero.debug("MinerU Markdown bridge " + this.VERSION + " started");
    },

    stop() {
        if (this.observer) Zotero.Notifier.unregisterObserver(this.observer);
        delete Zotero.Server.Endpoints["/mineru-bridge/v1"];
    },

    async pairing() {
        const override = Services.env.get("MINERU_ZOTERO_HOME");
        const home = override || PathUtils.join(Services.env.get("LOCALAPPDATA"), "ZoteroMinerU");
        return IOUtils.readJSON(PathUtils.join(home, "bridge.json"));
    },

    reply(status, data) {
        return [status, "application/json", JSON.stringify(data)];
    },

    async handle(request) {
        try {
            const header = name => typeof request.headers.get === "function"
                ? request.headers.get(name) : request.headers[name.toLowerCase()];
            if (header("Origin")) return this.reply(403, { ok: false, error: "不接受网页发起的桥接请求。" });
            let pairing;
            try { pairing = await this.pairing(); }
            catch (_) { return this.reply(403, { ok: false, error: "桥接配对认证失败：请先打开转换软件并保存设置。" }); }
            const supplied = header("X-MinerU-Bridge-Token") || "";
            const expected = pairing.token || "";
            let difference = supplied.length ^ expected.length;
            for (let i = 0; i < expected.length; i++) difference |= expected.charCodeAt(i) ^ (supplied.charCodeAt(i) || 0);
            if (expected.length < 32 || difference) return this.reply(403, { ok: false, error: "桥接配对认证失败。" });
            const data = request.data || {};
            if (data.op === "status") {
                return this.reply(200, { ok: true, protocol: this.PROTOCOL, version: this.VERSION, revision: this.revision,
                    catalog: true, standalone: true, summary_refresh: true, summary_pair: true,
                    boot: this.boot, data_directory: Zotero.DataDirectory.dir, zotero_version: Zotero.version });
            }
            if (data.op === "catalog") {
                return this.reply(200, { ok: true, items: await this.catalog(data.keys) });
            }
            if (data.op === "names") {
                if (!Array.isArray(data.keys) || data.keys.length > 500) throw new Error("请求条目数量无效。");
                const names = {};
                for (const key of data.keys) {
                    if (!/^[A-Z0-9]{8}$/.test(key)) throw new Error("条目标识无效。");
                    const item = await Zotero.Items.getByLibraryAndKeyAsync(Zotero.Libraries.userLibraryID, key);
                    if (!item || !item.isRegularItem()) continue;
                    try {
                        names[key] = Zotero.Attachments.getFileBaseNameFromItem(item, { formatString: this.NAME_TEMPLATE });
                    }
                    catch (error) { Zotero.logError(error); }
                }
                return this.reply(200, { ok: true, names });
            }
            if (data.op === "attach") {
                const pending = this.writes.then(() => this.attach(data, pairing));
                this.writes = pending.catch(() => {});
                return this.reply(200, { ok: true, ...(await pending) });
            }
            if (data.op === "trash") {
                const pending = this.writes.then(() => this.trash(data));
                this.writes = pending.catch(() => {});
                return this.reply(200, { ok: true, ...(await pending) });
            }
            return this.reply(400, { ok: false, error: "不支持的桥接操作。" });
        }
        catch (error) {
            Zotero.logError(error);
            return this.reply(400, { ok: false, error: String(error.message || error).slice(0, 400) });
        }
    },

    // Read only the fields shown by PaperSail. Do not hash files or serialize
    // annotations, full notes, tags, or the library's other bibliographic fields.
    async catalog(keys) {
        if (!Array.isArray(keys) || keys.some(k => typeof k !== "string" || !/^[A-Z0-9]{8}$/.test(k))) {
            throw new Error("分类标识无效。");
        }
        const lib = Zotero.Libraries.userLibraryID;
        const roots = new Map();
        if (keys.length) {
            for (const key of keys) {
                const c = await Zotero.Collections.getByLibraryAndKeyAsync(lib, key);
                if (!c || c.deleted) throw new Error("分类不存在，请重新扫描。");
                for (const i of c.getChildItems()) roots.set(i.key, i);
            }
        } else {
            for (const i of await Zotero.Items.getAll(lib, true, false)) roots.set(i.key, i);
        }
        const result = [];
        const add = (i, parentItem) => {
            if (!i || i.deleted || i.libraryID !== lib) return;
            const data = {itemType: Zotero.ItemTypes.getName(i.itemTypeID),
                dateAdded: i.dateAdded.replace(" ", "T") + "Z", title: i.getField("title") || ""};
            if (parentItem) data.parentItem = parentItem;
            else data.collections = i.getCollections().map(id => Zotero.Collections.get(id).key);
            if (i.isAttachment()) {
                data.contentType = i.attachmentContentType;
                data.linkMode = Zotero.Attachments.linkModeToName(i.attachmentLinkMode);
                data.url = i.getField("url");
                if (i.attachmentLinkMode !== Zotero.Attachments.LINK_MODE_LINKED_URL) {
                    data.filename = i.attachmentFilename;
                    data.path = i.getFilePath() || "";
                }
            } else if (i.isNote()) {
                data.note = i.getNoteTitle();
            } else {
                data.date = i.getField("date");
                data.url = i.getField("url");
            }
            result.push({key: i.key, data, meta: {creatorSummary: i.isRegularItem() ? i.getField("firstCreator") : ""}});
        };
        let lastYield = Date.now();
        for (const i of roots.values()) {
            if (i.deleted || i.parentID || (!i.isRegularItem() && !i.isAttachment())) continue;
            add(i);
            if (i.isRegularItem()) {
                const ids = [...i.getAttachments(false), ...i.getNotes(false)];
                if (ids.length) for (const child of await Zotero.Items.getAsync(ids)) add(child, i.key);
            }
            if (Date.now() - lastYield >= 12) {
                await Zotero.Promise.delay(1);
                lastYield = Date.now();
            }
        }
        return result;
    },

    normalized(path) {
        const file = Zotero.File.pathToFile(path);
        file.normalize();
        return file;
    },

    isMarkdownFile(item) {
        if (item.attachmentLinkMode === Zotero.Attachments.LINK_MODE_LINKED_URL) return false;
        const type = item.attachmentContentType || "";
        const name = item.attachmentFilename || "";
        return /markdown/i.test(type) || /\.(md|markdown)$/i.test(name);
    },

    // AI summary cards (SUM_作者_论文名称.md) are not the paper's full-text Markdown.
    isSummary(item) {
        return this.isMarkdownFile(item) && /^SUM_/i.test(item.attachmentFilename || "");
    },

    isMarkdown(item) {
        return this.isMarkdownFile(item) && !this.isSummary(item);
    },

    // Translated PDFs made by the converter: 双语_作者_论文名称.pdf (side by side) and 译文_作者_论文名称.pdf.
    isTranslation(item, prefix) {
        return item.attachmentLinkMode !== Zotero.Attachments.LINK_MODE_LINKED_URL &&
            item.attachmentContentType === "application/pdf" && (item.attachmentFilename || "").startsWith(prefix);
    },

    async summaryDigest(path) {
        const bytes = await IOUtils.read(path);
        const hash = await Zotero.getMainWindow().crypto.subtle.digest("SHA-256", bytes);
        return Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
    },

    async attachPair(data, pairing, parent) {
        const files = data.summary_pair;
        const old = data.previous || [];
        const sha = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
        if (!data.markdown_key || data.replace_key || data.note_html || !Array.isArray(files) || files.length !== 2 ||
            !Array.isArray(old) || old.length > 2 || new Set(old.map(o => o.key)).size !== old.length ||
            old.some(o => !/^[A-Z0-9]{8}$/.test(o.key) || !sha(o.sha256)) ||
            files.some((f, i) => !sha(f.sha256) || !this.normalized(f.file).leafName.startsWith(i ? "SUM_EN_" : "SUM_ZH_"))) {
            throw new Error("中英文总结参数无效。");
        }
        const current = async () => {
            const cards = [];
            for (const id of parent.getAttachments(false)) {
                const item = await Zotero.Items.getAsync(id);
                if (!item || item.deleted || !this.isSummary(item)) continue;
                const path = await item.getFilePathAsync();
                if (!path || item.parentID !== parent.id) throw new Error("已有总结不可读。");
                cards.push({id, key:item.key, path, sha256:await this.summaryDigest(path)});
            }
            return cards;
        };
        const match = (cards, expected) => cards.length === expected.length &&
            expected.every(o => cards.some(c => c.key === o.key && c.sha256 === o.sha256));
        const before = await current();
        if (!match(before, old)) {
            // A successful write may have lost its HTTP reply. Never create a third attachment.
            const done = files.map((f, i) => before.find(c => c.sha256 === f.sha256 &&
                this.normalized(c.path).leafName.startsWith(i ? "SUM_EN_" : "SUM_ZH_")));
            if (before.length === 2 && done.every(Boolean)) return {summaries:done};
            throw new Error("已有总结发生变化，未替换。请重新扫描。");
        }
        const created = [];
        try {
            for (const file of files) {
                const result = await this.attach({kind:"summary", file:file.file, mode:data.mode,
                    parent_key:parent.key, source_key:data.source_key, markdown_key:data.markdown_key,
                    title:this.normalized(file.file).leafName.slice(0, -3)}, pairing, [...before,...created]);
                created.push({...result, sha256:file.sha256});
            }
            const after = await current();
            if (!match(after, [...before,...created])) throw new Error("中英文总结写回校验失败。");
            if (before.length) await Zotero.Items.trashTx(before.map(c => c.id));
            return {summaries:created.map(item => after.find(c => c.key === item.key))};
        } catch (error) {
            if (created.length) await Zotero.Items.trashTx(created.map(c => c.id));
            throw error;
        }
    },

    async attach(data, pairing, companions = null) {
        const kind = data.kind || "markdown";
        if (!/^[A-Z0-9]{8}$/.test(data.parent_key) || (data.replace_key && !/^[A-Z0-9]{8}$/.test(data.replace_key))
                || !["import", "link"].includes(data.mode) || !["markdown", "summary", "translation"].includes(kind)) {
            throw new Error("附件参数无效。");
        }
        const libraryID = Zotero.Libraries.userLibraryID;
        if (!Zotero.Libraries.get(libraryID).editable) throw new Error("当前文库不可写。");
        const parent = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, data.parent_key);
        const standalone = parent && parent.isAttachment() && !parent.parentID &&
            parent.attachmentContentType === "application/pdf" && data.source_key === parent.key &&
            kind === "markdown" && !data.replace_key && parent.attachmentLinkMode !== Zotero.Attachments.LINK_MODE_LINKED_URL;
        if (!parent || parent.deleted || (!standalone && !parent.isRegularItem())) throw new Error("论文条目不存在或已删除。");

        if (data.source_key && !standalone) {
            if (!/^[A-Z0-9]{8}$/.test(data.source_key)) throw new Error("原文标识无效。");
            const source = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, data.source_key);
            if (!source || source.deleted || source.parentID !== parent.id || !source.isAttachment()
                    || source.attachmentContentType !== "application/pdf") {
                throw new Error("原 PDF 已删除或移动，未添加结果。");
            }
        }
        if (kind === "summary" && data.markdown_key) {
            if (!/^[A-Z0-9]{8}$/.test(data.markdown_key)) throw new Error("全文标识无效。");
            const md = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, data.markdown_key);
            if (!md || md.deleted || md.parentID !== parent.id || !this.isMarkdown(md)) {
                throw new Error("原 Markdown 已删除或移动，未添加总结。");
            }
        }
        if (kind === "summary" && data.summary_pair) return this.attachPair(data, pairing, parent);
        const file = this.normalized(data.file);
        const pdf = kind === "translation";
        const pattern = pdf ? /^(双语|译文)_.+\.pdf$/i : /\.md$/i;
        if (!file.exists() || !file.isFile() || !pattern.test(file.leafName)) {
            throw new Error(pdf ? "双语 PDF 文件不存在。" : "Markdown 文件不存在。");
        }
        const lower = file.path.toLowerCase();
        const separator = Zotero.isWin ? "\\" : "/";
        const permitted = (pairing.allowed_roots || []).some(rootPath => {
            const root = this.normalized(rootPath).path.replace(/[\\/]+$/, "");
            return lower.startsWith(root.toLowerCase() + separator) && !file.path.slice(root.length).split(/[\\/]+/).includes("..");
        });
        if (!permitted) throw new Error("文件不在转换软件的工作目录或输出目录中。");

        let replaced = null;
        const refresh = kind === "summary" && Boolean(data.expected_summary_sha256);
        if (refresh && (!data.replace_key || !data.markdown_key || data.note_html || !/^SUM_/i.test(file.leafName)
            || !/^[a-f0-9]{64}$/.test(data.expected_summary_sha256) || !/^[a-f0-9]{64}$/.test(data.candidate_sha256))) {
            throw new Error("重新总结缺少原卡片或新稿校验信息。");
        }
        const prefix = file.leafName.slice(0, 3);
        const sameKind = item => (kind === "summary" ? this.isSummary(item)
            : pdf ? this.isTranslation(item, prefix) : this.isMarkdown(item));
        const marker = "[PaperSail:" + parent.key + "] ";
        let candidates;
        if (standalone) {
            const s = new Zotero.Search();
            s.libraryID = libraryID;
            s.addCondition("itemType", "is", "attachment");
            s.addCondition("title", "contains", marker.trim());
            candidates = await s.search();
        } else candidates = parent.getAttachments(false);
        for (const id of candidates) {
            const existing = await Zotero.Items.getAsync(id);
            if (!existing || existing.deleted || !sameKind(existing)) continue;
            if (standalone && (existing.parentID || !existing.getField("title").startsWith(marker))) continue;
            const path = await existing.getFilePathAsync();
            if (companions) {
                if (!companions.some(c => c.key === existing.key) ||
                    (path && this.normalized(path).path.toLowerCase() === lower)) {
                    throw new Error("总结附件有冲突，未替换。");
                }
                continue;
            }
            if (refresh && (existing.key !== data.replace_key || replaced)) {
                throw new Error("已有总结不唯一或已更换，请重新扫描。");
            }
            if (path && this.normalized(path).path.toLowerCase() === lower) {
                if (refresh) throw new Error("必须先生成独立候选稿。");
                return { key: existing.key, path, skipped: true, reason: "same_file" };
            }
            if (data.replace_key && existing.key === data.replace_key) { replaced = existing; continue; }
            // A paper that already has a Markdown (or a summary card, or a bilingual PDF) is never given a second one.
            if (!data.replace_key) return { key: existing.key, path: path || "", skipped: true, reason: "existing" };
        }

        if (data.replace_key && !replaced) throw new Error("待更新的卡片已改变，请重新扫描。");
        if (refresh && await this.summaryDigest(await replaced.getFilePathAsync()) !== data.expected_summary_sha256) {
            throw new Error("旧总结内容发生变化，未替换。");
        }
        const options = { file: file.path, parentItemID: parent.id, title: String(data.title || file.leafName).slice(0, 240),
            contentType: pdf ? "application/pdf" : "text/markdown" };
        if (!pdf) options.charset = "utf-8";
        if (standalone) {
            if (parent.parentID || parent.deleted) throw new Error("独立 PDF 已移动或删除。");
            delete options.parentItemID;
            options.collections = parent.getCollections();
            options.title = marker + file.leafName;
        }
        const item = data.mode === "link"
            ? await Zotero.Attachments.linkFromFile(options)
            : await Zotero.Attachments.importFromFile(options);
        if (companions) return {key:item.key, id:item.id};
        let noteKey = "";
        if (kind === "summary" && data.note_html) {
            try {
                const note = new Zotero.Item("note");
                note.libraryID = libraryID;
                note.parentID = parent.id;
                note.setNote(String(data.note_html).slice(0, 500000));
                await note.saveTx();
                noteKey = note.key;
            }
            catch (error) {
                // Only retire the new attachment. A retry can reuse the saved local card.
                item.deleted = true;
                await item.saveTx();
                throw error;
            }
        }
        if (refresh) {
            try {
                const current = await item.getFilePathAsync();
                if (!current || !this.isSummary(item) || item.parentID !== parent.id
                    || await this.summaryDigest(current) !== data.candidate_sha256) {
                    throw new Error("新总结附件未通过读回校验。");
                }
                for (const id of parent.getAttachments(false)) {
                    const child = await Zotero.Items.getAsync(id);
                    if (child && !child.deleted && this.isSummary(child) && child.key !== item.key && child.key !== replaced.key) {
                        throw new Error("写回期间出现另一份总结，未替换。");
                    }
                }
                if (replaced.deleted || replaced.parentID !== parent.id || !this.isSummary(replaced)
                    || await this.summaryDigest(await replaced.getFilePathAsync()) !== data.expected_summary_sha256) {
                    throw new Error("写回期间旧总结发生变化，未替换。");
                }
                await Zotero.Items.trashTx([replaced.id]);
                return { key:item.key, path:current, skipped:false, replaced:replaced.key, note_key:"" };
            } catch (error) {
                // No external file is edited. Revert only this candidate on verification failure.
                if (!replaced.deleted) await Zotero.Items.trashTx([item.id]);
                throw error;
            }
        }
        if (replaced) {
            replaced.deleted = true;
            await replaced.saveTx();
        }
        return { key: item.key, path: (await item.getFilePathAsync()) || file.path, skipped: false,
            replaced: replaced ? replaced.key : "", note_key: noteKey };
    },

    // Moves attachments/notes of one paper to the Zotero trash (recoverable there). Never touches the paper itself
    // or anything belonging to another item, and never erases files.
    async trash(data) {
        if (!/^[A-Z0-9]{8}$/.test(data.parent_key) || !Array.isArray(data.keys) || !data.keys.length || data.keys.length > 50
                || data.keys.some(key => !/^[A-Z0-9]{8}$/.test(key))) {
            throw new Error("删除参数无效。");
        }
        const libraryID = Zotero.Libraries.userLibraryID;
        if (!Zotero.Libraries.get(libraryID).editable) throw new Error("当前文库不可写。");
        const parent = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, data.parent_key);
        if (!parent || !parent.isRegularItem()) throw new Error("论文条目不存在。");
        const items = [];
        for (const key of data.keys) {
            const item = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, key);
            if (!item || item.deleted) continue;
            if (item.parentID !== parent.id || !(item.isAttachment() || item.isNote())) {
                throw new Error("只能删除该论文条目下的附件或笔记。");
            }
            items.push(item);
        }
        if (items.length) {
            if (typeof Zotero.Items.trashTx === "function") {
                await Zotero.Items.trashTx(items.map(item => item.id));
            }
            else {
                for (const item of items) {
                    item.deleted = true;
                    await item.saveTx();
                }
            }
        }
        return { trashed: items.map(item => item.key) };
    }
};
