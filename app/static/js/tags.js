// MangaFlow Local - Custom Tags System (ported from Snippet L)

function mfShowModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.style.display = 'flex';
}
function mfHideModal(id) {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
}

function mfConfirm(message) {
    return new Promise(resolve => {
        document.getElementById('mfConfirmDesc').textContent = message;
        mfShowModal('mfConfirmModal');
        const btnOk = document.getElementById('mfConfirmOk');
        const btnCancel = document.getElementById('mfConfirmCancel');
        const cleanup = () => {
            mfHideModal('mfConfirmModal');
            btnOk.onclick = null;
            btnCancel.onclick = null;
        };
        btnOk.onclick = () => { cleanup(); resolve(true); };
        btnCancel.onclick = () => { cleanup(); resolve(false); };
    });
}

const MF_DEFAULT_GENRES = [
    'Action', 'Adventure', 'Comedy', 'Drama', 'Fantasy', 'Horror',
    'Mystery', 'Romance', 'Sci-Fi', 'Slice of Life', 'Thriller', 'Sports'
];
const MF_DEFAULT_THEMES = [
    'Isekai', 'Reincarnation', 'Villainess', 'System / LitRPG', 'Martial Arts',
    'School Life', 'Magic', 'Manhwa', 'Manhua', 'Harem', 'Survival',
    'Time Travel', 'Supernatural', 'Historical', 'Psychological', 'Mecha',
    'Shounen', 'Seinen', 'Shoujo', 'Josei'
];

let tagManagerTargetId = null;
let tagManagerSelectedTags = [];
let bulkTagSelectedTags = [];
let activeTagFilters = [];

function getUserCustomTagsKey() {
    const user = (window.MangaFlow && window.MangaFlow.user) ? window.MangaFlow.user : 'local';
    return 'mf_custom_tags_' + user;
}

function getAllCustomTagsInLibrary() {
    const allTags = new Set();
    const tagKey = getUserCustomTagsKey();
    try {
        JSON.parse(localStorage.getItem(tagKey) || '[]').forEach(t => allTags.add(t));
    } catch (e) {}

    if (typeof globalMangaList !== 'undefined') {
        globalMangaList.forEach(m => {
            if (Array.isArray(m.tags)) {
                m.tags.forEach(t => {
                    if (!MF_DEFAULT_GENRES.includes(t) && !MF_DEFAULT_THEMES.includes(t)) {
                        allTags.add(t);
                    }
                });
            }
        });
    }
    const combined = [...allTags].sort();
    localStorage.setItem(tagKey, JSON.stringify(combined));
    return combined;
}

function buildTagGrid(containerId, tagList, selectedTags, onToggle) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = '';
    tagList.forEach(tag => {
        const el = document.createElement('span');
        el.className = 'mf-tag-option' + (selectedTags.includes(tag) ? ' active' : '');
        el.textContent = tag;
        el.onclick = () => onToggle(tag, el);
        container.appendChild(el);
    });
}

window.renderMangaTagsHTML = function(manga) {
    const tags = Array.isArray(manga.tags) ? manga.tags : [];
    const count = tags.length;
    const hasTags = count > 0;
    const rowCls = hasTags ? 'has-tags' : 'no-tags';
    const onclick = hasTags ? `onclick="showAllTagsPopup(event, '${manga.id}')"` : '';
    const title = hasTags ? `Click to view ${count} tag${count > 1 ? 's' : ''}` : 'No tags assigned';
    return `<div class="mf-tag-badge-row ${rowCls}" ${onclick} title="${title}"><span class="mf-badge mf-tag-badge">🏷️ Tags: ${count}</span></div>`;
};

function showAllTagsPopup(event, mangaId) {
    event.stopPropagation();
    const popup = document.getElementById('allTagsPopup');
    const listEl = document.getElementById('allTagsPopupList');
    const manga = globalMangaList.find(m => m.id === mangaId);
    const tags = (manga && Array.isArray(manga.tags)) ? manga.tags : [];
    listEl.innerHTML = '';
    tags.forEach(t => {
        const span = document.createElement('span');
        span.className = 'mf-tag-pill';
        span.textContent = t;
        listEl.appendChild(span);
    });
    popup.style.display = 'block';
}

document.addEventListener('click', function(e) {
    const popup = document.getElementById('allTagsPopup');
    if (popup && !popup.contains(e.target) && !e.target.closest('.mf-tag-badge-row.has-tags')) {
        popup.style.display = 'none';
    }
});

function toggleTagInList(tag, list, el) {
    const idx = list.indexOf(tag);
    if (idx === -1) {
        list.push(tag);
        el.classList.add('active');
    } else {
        list.splice(idx, 1);
        el.classList.remove('active');
    }
}

window.openTagManager = function(mangaId) {
    const manga = globalMangaList.find(m => m.id === mangaId);
    if (!manga) return;
    tagManagerTargetId = mangaId;
    tagManagerSelectedTags = Array.isArray(manga.tags) ? [...manga.tags] : [];
    document.getElementById('tagManagerSubtitle').textContent = `Tagging: "${manga.manga_title}"`;

    const customTags = getAllCustomTagsInLibrary();
    buildTagGrid('tagGenreGrid', MF_DEFAULT_GENRES, tagManagerSelectedTags, (tag, el) => toggleTagInList(tag, tagManagerSelectedTags, el));
    buildTagGrid('tagThemeGrid', MF_DEFAULT_THEMES, tagManagerSelectedTags, (tag, el) => toggleTagInList(tag, tagManagerSelectedTags, el));
    buildCustomTagGridWithDelete('tagCustomGrid', customTags, tagManagerSelectedTags);
    document.getElementById('singleTagCustomInput').value = '';
    mfShowModal('tagManagerModal');
};

function closeTagManager() {
    mfHideModal('tagManagerModal');
    tagManagerTargetId = null;
}

function buildCustomTagGridWithDelete(containerId, tagList, selectedTags) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = '';
    tagList.forEach(tag => appendCustomTagPill(container, tag, selectedTags.includes(tag), selectedTags));
}

function appendCustomTagPill(container, tag, isActive, selectedTags) {
    const el = document.createElement('span');
    el.className = 'mf-tag-option' + (isActive ? ' active' : '');
    const label = document.createElement('span');
    label.textContent = tag;
    el.appendChild(label);

    const removeBtn = document.createElement('button');
    removeBtn.textContent = '×';
    removeBtn.style.cssText = 'background:none;border:none;color:inherit;cursor:pointer;font-size:1rem;margin-left:4px;padding:0;opacity:0.75;';
    removeBtn.onclick = async (e) => {
        e.stopPropagation();
        const idx = selectedTags.indexOf(tag);
        if (idx > -1) selectedTags.splice(idx, 1);
        el.remove();
        await autoSaveTagsForManga();
    };
    el.appendChild(removeBtn);
    el.onclick = (e) => {
        if (e.target.tagName === 'BUTTON') return;
        toggleTagInList(tag, selectedTags, el);
    };
    container.appendChild(el);
}

function addSingleCustomTag() {
    const input = document.getElementById('singleTagCustomInput');
    const val = input.value.trim();
    if (!val) return;
    if (!tagManagerSelectedTags.includes(val)) {
        tagManagerSelectedTags.push(val);
    }
    const tagKey = getUserCustomTagsKey();
    let stored = [];
    try { stored = JSON.parse(localStorage.getItem(tagKey) || '[]'); } catch (e) {}
    if (!stored.includes(val)) {
        stored.push(val);
        localStorage.setItem(tagKey, JSON.stringify(stored));
    }
    appendCustomTagPill(document.getElementById('tagCustomGrid'), val, true, tagManagerSelectedTags);
    input.value = '';
    input.focus();
}

async function autoSaveTagsForManga() {
    if (!tagManagerTargetId) return;
    const id = tagManagerTargetId;
    const tags = [...tagManagerSelectedTags];
    const res = await apiFetch('/api/library/' + id, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tags }),
    });
    if (res.ok) {
        const m = globalMangaList.find(x => x.id === id);
        if (m) m.tags = tags;
        patchCardTagsDOM(id, tags);
        showToast('✅ Tag saved!');
    }
}

async function saveTagsForManga() {
    if (!tagManagerTargetId) return;
    const id = tagManagerTargetId;
    const tags = [...tagManagerSelectedTags];
    closeTagManager();
    const res = await apiFetch('/api/library/' + id, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tags }),
    });
    if (res.ok) {
        const m = globalMangaList.find(x => x.id === id);
        if (m) m.tags = tags;
        patchCardTagsDOM(id, tags);
        showToast('✅ Tags saved!');
    }
}

window.openBulkTagModal = function() {
    if (!selectedMangaIds.size) return;
    bulkTagSelectedTags = [];
    document.getElementById('bulkTagSubtitle').textContent = `Applying tags to ${selectedMangaIds.size} selected mangas.`;
    const customTags = getAllCustomTagsInLibrary();
    buildTagGrid('bulkTagGenreGrid', MF_DEFAULT_GENRES, bulkTagSelectedTags, (tag, el) => toggleTagInList(tag, bulkTagSelectedTags, el));
    buildTagGrid('bulkTagThemeGrid', MF_DEFAULT_THEMES, bulkTagSelectedTags, (tag, el) => toggleTagInList(tag, bulkTagSelectedTags, el));
    buildTagGrid('bulkTagCustomGrid', customTags, bulkTagSelectedTags, (tag, el) => toggleTagInList(tag, bulkTagSelectedTags, el));
    document.getElementById('bulkTagCustomInput').value = '';
    mfShowModal('bulkTagModal');
};
function closeBulkTagModal() { mfHideModal('bulkTagModal'); }
function addBulkCustomTag() {
    const input = document.getElementById('bulkTagCustomInput');
    const val = input.value.trim();
    if (!val || bulkTagSelectedTags.includes(val)) { input.value = ''; return; }
    bulkTagSelectedTags.push(val);
    const el = document.createElement('span');
    el.className = 'mf-tag-option active';
    el.textContent = val;
    el.onclick = () => toggleTagInList(val, bulkTagSelectedTags, el);
    document.getElementById('bulkTagCustomGrid').appendChild(el);
    input.value = '';
}
async function saveBulkTags() {
    if (!selectedMangaIds.size || !bulkTagSelectedTags.length) { closeBulkTagModal(); return; }
    closeBulkTagModal();
    const ids = Array.from(selectedMangaIds);
    for (const id of ids) {
        const manga = globalMangaList.find(m => m.id === id);
        const existing = (manga && Array.isArray(manga.tags)) ? manga.tags : [];
        const merged = [...new Set([...existing, ...bulkTagSelectedTags])];
        await apiFetch('/api/library/' + id, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tags: merged }),
        });
        if (manga) manga.tags = merged;
        patchCardTagsDOM(id, merged);
    }
    showToast(`✅ Tags applied to ${ids.length} mangas!`);
    toggleSelectionMode();
}

function patchCardTagsDOM(mangaId, tags) {
    const card = document.getElementById('card-' + mangaId);
    if (!card) return;
    const newHTML = window.renderMangaTagsHTML({ id: mangaId, tags });
    const existing = card.querySelector('.mf-tag-badge-row');
    if (existing) existing.outerHTML = newHTML;
}

window.openTagFilterModal = function() {
    const customTags = getAllCustomTagsInLibrary();
    buildTagGrid('filterGenreGrid', MF_DEFAULT_GENRES, activeTagFilters, (tag, el) => { toggleTagInList(tag, activeTagFilters, el); updateTagFilterLabel(); });
    buildTagGrid('filterThemeGrid', MF_DEFAULT_THEMES, activeTagFilters, (tag, el) => { toggleTagInList(tag, activeTagFilters, el); updateTagFilterLabel(); });
    buildFilterCustomTagGrid('filterCustomGrid', customTags, activeTagFilters);
    document.getElementById('filterTagCustomInput').value = '';
    updateTagFilterLabel();
    mfShowModal('tagFilterModal');
};
function closeTagFilterModal() { mfHideModal('tagFilterModal'); }

function buildFilterCustomTagGrid(containerId, tagList, selectedTags) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = '';
    tagList.forEach(tag => appendFilterCustomTagPill(container, tag, selectedTags.includes(tag), selectedTags));
}
function appendFilterCustomTagPill(container, tag, isActive, selectedTags) {
    const el = document.createElement('span');
    el.className = 'mf-tag-option' + (isActive ? ' active' : '');
    el.dataset.tagVal = tag;
    const label = document.createElement('span');
    label.textContent = tag;
    el.appendChild(label);

    const removeBtn = document.createElement('button');
    removeBtn.textContent = '×';
    removeBtn.style.cssText = 'background:none;border:none;color:inherit;cursor:pointer;font-size:1rem;margin-left:4px;padding:0;opacity:0.75;';
    removeBtn.onclick = async (e) => {
        e.stopPropagation();
        const confirmed = await mfConfirm(`Permanently delete custom tag "${tag}" from all mangas?`);
        if (!confirmed) return;
        el.remove();
        const idx = selectedTags.indexOf(tag);
        if (idx > -1) selectedTags.splice(idx, 1);
        updateTagFilterLabel();
        await deleteGlobalCustomTag(tag);
    };
    el.appendChild(removeBtn);
    el.onclick = (e) => {
        if (e.target.tagName === 'BUTTON') return;
        toggleTagInList(tag, selectedTags, el);
        updateTagFilterLabel();
    };
    container.appendChild(el);
}
async function deleteGlobalCustomTag(tag) {
    const tagKey = getUserCustomTagsKey();
    let stored = [];
    try { stored = JSON.parse(localStorage.getItem(tagKey) || '[]'); } catch (e) {}
    localStorage.setItem(tagKey, JSON.stringify(stored.filter(t => t !== tag)));
    for (const m of globalMangaList) {
        if (Array.isArray(m.tags) && m.tags.includes(tag)) {
            m.tags = m.tags.filter(t => t !== tag);
            patchCardTagsDOM(m.id, m.tags);
            await apiFetch('/api/library/' + m.id, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tags: m.tags }),
            });
        }
    }
    showToast(`✅ Tag "${tag}" deleted.`);
}
function addFilterCustomTag() {
    const input = document.getElementById('filterTagCustomInput');
    const val = input.value.trim();
    if (!val) return;
    const tagKey = getUserCustomTagsKey();
    let stored = [];
    try { stored = JSON.parse(localStorage.getItem(tagKey) || '[]'); } catch (e) {}
    if (!stored.includes(val)) { stored.push(val); localStorage.setItem(tagKey, JSON.stringify(stored)); }
    const grid = document.getElementById('filterCustomGrid');
    if (!grid.querySelector(`[data-tag-val="${val}"]`)) {
        appendFilterCustomTagPill(grid, val, false, activeTagFilters);
    }
    input.value = '';
}
function updateTagFilterLabel() {
    const el = document.getElementById('tagFilterActiveLabel');
    el.textContent = activeTagFilters.length ? `Filtering by: ${activeTagFilters.join(', ')}` : 'Select one or more tags to filter your library.';
}
function applyTagFilter() {
    closeTagFilterModal();
    updateTagFilterButton();
    filterLibrary();
}
function clearTagFilter() {
    activeTagFilters = [];
    closeTagFilterModal();
    updateTagFilterButton();
    filterLibrary();
}
function updateTagFilterButton() {
    const btn = document.getElementById('btnTagFilter');
    const banner = document.getElementById('mfTagFilterBanner');
    btn.classList.toggle('active', activeTagFilters.length > 0);
    banner.style.display = activeTagFilters.length > 0 ? 'flex' : 'none';
    if (activeTagFilters.length > 0) {
        document.getElementById('mfTagFilterLabel').textContent = `🏷️ Filtering by: ${activeTagFilters.join(', ')}`;
    }
}
window.applyTagFilters = function(list) {
    if (!activeTagFilters.length) return list;
    return list.filter(m => {
        const tags = Array.isArray(m.tags) ? m.tags : [];
        return activeTagFilters.every(t => tags.includes(t));
    });
};
