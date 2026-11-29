import { initCreator, renderPlotEssentials } from './creator.js';
import { initWorldGallery, setWorldArtwork } from './world-gallery.js';
import { renderSchoolPlot, renderSchoolSaves, schoolAdventures } from './school-adventures.js';

const historyKey = 'stepone.chat.v1';
const characterKey = 'stepone.character.v1';
const selectedWorldKey = 'stepone.world.v1';
const activeSchoolSaveKey = 'stepone.active-school-save.v1';
const viewKey = 'stepone.view.v1';
const creatorDraftKey = 'stepone.creator-draft.v1';
const legacyWorldId = 'dc_world';
const plotSidebarKey = 'stepone.plot-sidebar-open.v1';
const narrationSettingsKey = 'stepone.narration.v1';
const sceneMemoryInterval = 5;
const profileFields = ['name', 'gender', 'race', 'class', 'faction', 'location', 'alignment'];
const creatorView = document.querySelector('#creator-view');
const restoreViewStatus = document.querySelector('#restore-view-status');
const characterForm = document.querySelector('#character-form');
const storyView = document.querySelector('#story-view');
const showHome = document.querySelector('#show-home');
const showCreator = document.querySelector('#show-creator');
const showStory = document.querySelector('#show-story');
const startCreator = document.querySelector('#start-creator');
const resumeStory = document.querySelector('#resume-story');
const quickstart = document.querySelector('#quickstart');
const landingLinks = Array.from(document.querySelectorAll('a[data-landing-link]'));
const worldSection = document.querySelector('#world');
const worldStatus = document.querySelector('#world-status');
const retryWorlds = document.querySelector('#world-load-retry');
const worldPreview = document.querySelector('#world-preview');
const previewArtwork = worldPreview.querySelector('.world-preview-artwork');
const previewDescription = document.querySelector('#world-preview-description');
const previewClose = document.querySelector('#world-preview-close');
const previewStatus = document.querySelector('#creator-entry-status');
const worldSaveList = document.querySelector('#world-save-list');
const worldSaveStatus = document.querySelector('#world-save-status');
const storySaveStatus = document.querySelector('#story-save-status');
const retryStorySave = document.querySelector('#retry-story-save');
const selectedWorldName = document.querySelector('#selected-world-name');
const creatorWorldName = document.querySelector('#creator-world-name');
const storyWorldName = document.querySelector('#story-world-name');
const storyHeading = document.querySelector('#story-heading');
const storyPlot = document.querySelector('#story-plot');
const plotSidebar = document.querySelector('#story-plot-panel');
const storyLayout = document.querySelector('.story-layout');
const togglePlotSidebar = document.querySelector('#toggle-story-plot');
const innerSelfPanel = document.querySelector('#inner-self');
const innerSelfCount = document.querySelector('#inner-self-count');
const innerSelfStatus = document.querySelector('#inner-self-status');
const innerSelfMemories = document.querySelector('#inner-self-memories');
const innerSelfCharacter = document.querySelector('#inner-self-character');
const innerSelfYaml = document.querySelector('#inner-self-yaml');
const copyInnerSelf = document.querySelector('#inner-self-copy');
const innerSelfCopyStatus = document.querySelector('#inner-self-copy-status');
const sceneMemoriesPanel = document.querySelector('#scene-memories');
const sceneMemoriesStatus = document.querySelector('#scene-memories-status');
const sceneMemoriesList = document.querySelector('#scene-memories-list');
const sceneMemoryCount = document.querySelector('#scene-memory-count');
const recoverSceneMemoryButton = document.querySelector('#recover-scene-memory');
const replyLengthControl = document.querySelector('#reply-length');
const contextTokensControl = document.querySelector('#context-tokens');
const thoughtWordsControl = document.querySelector('#thought-words');
const sceneMemoryWordsControl = document.querySelector('#scene-memory-words');
const beginAdventure = document.querySelector('#begin-adventure');
const takeTurn = document.querySelector('#take-turn');
const continueStory = document.querySelector('#continue-story');
const retryTurn = document.querySelector('#retry-turn');
const editTurn = document.querySelector('#edit-turn');
const eraseTurn = document.querySelector('#erase-turn');
const turnComposer = document.querySelector('#turn-composer');
const turnForm = document.querySelector('#turn-form');
const turnInputLabel = document.querySelector('#turn-input-label');
const turnInput = document.querySelector('#turn-input');
const turnSubmit = document.querySelector('#turn-submit');
const turnHelp = document.querySelector('#turn-help');
const turnError = document.querySelector('#turn-error');
const turnCancel = document.querySelector('#turn-cancel');
const newChat = document.querySelector('#new-chat');
const messages = document.querySelector('#messages');
const emptyState = document.querySelector('#empty-state');
const pending = document.querySelector('#pending');
const error = document.querySelector('#error');
const scrollArea = document.querySelector('#scroll-area');
const viewContext = document.querySelector('#view-context');
const contextDialog = document.querySelector('#context-dialog');
const closeContext = document.querySelector('#context-dialog-close');
const contextEmpty = document.querySelector('#context-empty');
const contextReport = document.querySelector('#context-report');
const contextPromptTokens = document.querySelector('#context-prompt-tokens');
const contextCompletionTokens = document.querySelector('#context-completion-tokens');
const contextModel = document.querySelector('#context-model');
const contextInputLimit = document.querySelector('#context-input-limit');
const contextRetrievalLimit = document.querySelector('#context-retrieval-limit');
const contextEstimatedRetrieval = document.querySelector('#context-estimated-retrieval');
const contextEstimatedInput = document.querySelector('#context-estimated-input');
const contextRetrieval = document.querySelector('#context-retrieval');
const contextMeter = document.querySelector('#context-meter');
const contextLegend = document.querySelector('#context-legend');
const contextSections = document.querySelector('#context-sections');
const contextDetails = document.querySelector('#context-details');
const contextUsageDetails = document.querySelector('#context-usage-details');
const contextTurnUsage = document.querySelector('#context-turn-usage');
const contextEditUsage = document.querySelector('#context-edit-usage');
const contextRecordedUsage = document.querySelector('#context-recorded-usage');
const refreshRecordedUsage = document.querySelector('#refresh-recorded-usage');
const promptLayerIds = ['master_prompt', 'world_prompt', 'prose_layer'];
const systemSectionIds = ['instructions', 'plot', 'lore', 'narration', 'retry', 'inner_self', 'scene_memories', ...promptLayerIds];
const retrievalLabels = {
  ready: 'Hindsight recall complete.',
  indexing: 'The Hindsight index was still catching up.',
  partial: 'Hindsight retrieval was incomplete.',
  unavailable: 'Hindsight recall was unavailable.',
  fallback: 'This saved turn used local context.',
};
const recallStatusLabels = {
  ready: 'Hindsight recall completed.',
  partial: 'One Hindsight search was unavailable.',
  unavailable: 'Hindsight recall was unavailable.',
};
const contextSourceLabels = {
  recent_scene: 'Recent scene excerpts',
  lore: 'Lore',
  observations: 'Observations',
  inner_self: 'NPC thoughts',
  gm_history: 'GM-only scene history',
};
const storyIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const worldIdPattern = /^[a-z0-9]+(?:[_-][a-z0-9]+)*$/;
const numberFormat = new Intl.NumberFormat();
const durationFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const costFormat = new Intl.NumberFormat(undefined, {
  style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 8,
});
const callKindLabels = {
  narrator: 'Narrator', gm_narrator: 'GM resolution', discovery: 'NPC discovery', presence: 'Presence check', thoughts: 'NPC thoughts',
  scene_memory: 'Scene memory',
};
const textEncoder = new TextEncoder();
const contextEdited = document.createElement('p');
contextEdited.className = 'context-model-line';
contextEdited.textContent = 'The last reply was edited after generation.';
contextEdited.hidden = true;
contextModel.parentElement.after(contextEdited);

const turnModes = {
  take: {
    label: 'What do you do next?',
    submit: 'Send turn',
    help: 'Enter to send · Shift+Enter for a new line',
  },
  retry: {
    label: 'What would you like to be different?',
    submit: 'Retry',
    help: 'Leave blank for a fresh take.',
  },
};
const turnDrafts = { take: '', retry: '' };
const worldSaves = new Map();
let selectedWorld;
let previewWorld;
let previewTrigger;
let previewSaves = null;
let previewSaveRequest;
let previewSaveError = false;
let quickstartRequest;
let history = [];
let contexts = [];
let storyId = null;
let profile = null;
let activeSchoolSave = null;
let currentView = 'landing';
let pendingView;
let plotReady;
let sidebarRevealFrame;
let sending = false;
let turnMode;
let restoredComposer = false;
let replyEditor;
const emptyInnerSelf = { status: 'ready', characters: [] };
let innerSelf = emptyInnerSelf;
let innerSelfLoading = false;
let innerSelfRevision = 0;
let innerSelfSelectedId = '';
let recoveringSceneMemoryEnd = 0;
let sceneMemoryRecoveryError = '';
let recordedUsageRequest = 0;

const creator = initCreator({
  onBack() {
    openView('landing', { focus: true, section: worldSection });
  },
  onDraftChange(worldId, draft) {
    saveSession(worldStorageKey(creatorDraftKey, worldId), draft);
  },
  onCreate(newProfile) {
    if (selectedWorld.creator === 'school') return createSchoolAdventure(newProfile.character);
    profile = newProfile;
    saveSession(worldStorageKey(characterKey, selectedWorld.id), profile);
    updatePlotCard();
    updateTurnActions();
    closeWorldPreview();
    openView('story', { focus: true });
    beginOpeningTurn();
  },
});
const worldGallery = initWorldGallery({ onPreview: openWorldPreview });

updatePlotCard();
const savedSidebarOpen = readLocal(plotSidebarKey) ?? readSession(plotSidebarKey);
setPlotSidebarOpen(savedSidebarOpen !== false);
if (typeof savedSidebarOpen === 'boolean') savePreference(plotSidebarKey, savedSidebarOpen);
renderInnerSelf();
const savedNarration = readNarrationPreferences();
const savedReplyLength = savedNarration?.reply_length;
if (Array.from(replyLengthControl.options).some(({ value }) => value === savedReplyLength)) {
  replyLengthControl.value = savedReplyLength;
}
initNarrationRange(contextTokensControl, 'tokens', 'context_tokens', savedNarration.context_tokens);
initNarrationRange(thoughtWordsControl, 'words', 'thought_words', savedNarration.thought_words);
initNarrationRange(sceneMemoryWordsControl, 'words', 'scene_memory_words', savedNarration.scene_memory_words);
if (Object.keys(savedNarration).length) savePreference(narrationSettingsKey, getNarrationSettings());
replyLengthControl.addEventListener('change', () => saveNarrationPreference('reply_length', replyLengthControl.value));
if ('scrollRestoration' in window.history) window.history.scrollRestoration = 'manual';
initializeView();
updateTurnActions();
loadWorlds();

showCreator.addEventListener('click', () => openView('creator', { focus: true }));
showStory.addEventListener('click', () => openView('story', { focus: true }));
retryWorlds.addEventListener('click', loadWorlds);
previewClose.addEventListener('click', () => closeWorldPreview({ restoreFocus: true }));
worldPreview.addEventListener('cancel', (event) => {
  event.preventDefault();
  closeWorldPreview({ restoreFocus: true });
});
startCreator.addEventListener('click', () => enterPreviewWorld('creator'));
resumeStory.addEventListener('click', () => {
  if (previewWorld?.creator === 'school') {
    if (!previewSaves) {
      loadPreviewSaves();
      return;
    }
    renderSchoolSaves(worldSaveList, previewSaves, resumeSchoolAdventure);
    worldSaveList.querySelector('button')?.focus();
    return;
  }
  enterPreviewWorld('story');
});
retryStorySave.addEventListener('click', () => {
  if (!activeSchoolSave || activeSchoolSave.failure?.status === 409) return;
  activeSchoolSave.failure = null;
  flushSchoolSave();
});
quickstart.addEventListener('click', startPreviewQuickstart);
for (const link of [showHome, ...landingLinks]) {
  link.addEventListener('click', (event) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    openView('landing', { focus: true, section: getLandingSection(link.hash) });
  });
}
window.addEventListener('hashchange', () => {
  const section = getLandingSection(window.location.hash);
  if (section) openView('landing', { section });
});
window.addEventListener('pagehide', () => rememberView());
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') rememberView();
});
togglePlotSidebar.addEventListener('click', () => {
  const open = plotSidebar.inert;
  setPlotSidebarOpen(open);
  savePreference(plotSidebarKey, open);
});
plotSidebar.addEventListener('click', followSidebarDisclosure);
for (const event of ['wheel', 'pointerdown', 'touchmove']) {
  plotSidebar.addEventListener(event, cancelSidebarReveal, { passive: true });
}
for (const panel of [innerSelfPanel, sceneMemoriesPanel]) {
  panel.addEventListener('toggle', () => {
    const refreshMemories = history.length > 0 && !sending && !recoveringSceneMemoryEnd;
    if (panel.open && !innerSelfLoading && (!innerSelf || refreshMemories)) loadInnerSelf();
  });
}
recoverSceneMemoryButton.addEventListener('click', recoverSceneMemory);
innerSelfCharacter.addEventListener('change', () => {
  innerSelfSelectedId = innerSelfCharacter.value;
  renderSelectedMemory();
});
copyInnerSelf.addEventListener('click', async () => {
  const characterId = innerSelfSelectedId;
  const revision = innerSelfRevision;
  try {
    await navigator.clipboard.writeText(innerSelfYaml.textContent);
    if (revision === innerSelfRevision && characterId === innerSelfSelectedId) {
      innerSelfCopyStatus.textContent = 'YAML copied.';
    }
  } catch {
    if (revision === innerSelfRevision && characterId === innerSelfSelectedId) {
      innerSelfCopyStatus.textContent = 'Clipboard unavailable. You can select and copy the YAML above.';
    }
  }
});
beginAdventure.addEventListener('click', beginOpeningTurn);
takeTurn.addEventListener('click', () => openTurnComposer('take'));
continueStory.addEventListener('click', () => sendTurn('Continue', continueStory));
retryTurn.addEventListener('click', () => openTurnComposer('retry'));
editTurn.addEventListener('click', openReplyEditor);
eraseTurn.addEventListener('click', () => {
  if (sending || !history.length) return;
  closeTurnEditors();
  history.splice(-2);
  contexts.pop();
  messages.lastElementChild.remove();
  turnDrafts.retry = '';
  error.textContent = '';
  updateStory(contexts.length);
  setInnerSelf(history.length ? null : emptyInnerSelf);
  if (!activeSchoolSave && storyId && !innerSelfLoading) {
    // The browser owns the DC transcript, so tell any recovery job which prefix is still active.
    fetch('/api/inner-self', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ story_id: storyId, world_id: selectedWorld.id, messages: history }),
    }).catch(() => {});
  }
  if (!history.length) takeTurn.focus();
  scrollToLatest();
});
viewContext.addEventListener('click', () => {
  renderContextReport();
  if (contextDetails) contextDetails.open = false;
  contextUsageDetails.open = false;
  contextDialog.showModal();
});
contextUsageDetails.addEventListener('toggle', () => {
  if (contextUsageDetails.open) loadRecordedUsage();
});
refreshRecordedUsage.addEventListener('click', loadRecordedUsage);
closeContext.addEventListener('click', () => contextDialog.close());
contextDialog.addEventListener('close', () => viewContext.focus());

turnCancel.addEventListener('click', () => closeTurnComposer({ focus: true }));
turnComposer.addEventListener('transitionend', (event) => {
  if (event.target !== turnComposer || event.propertyName !== 'grid-template-rows' || turnComposer.inert || restoredComposer) return;
  scrollArea.scrollTo({ top: scrollArea.scrollHeight, behavior: 'smooth' });
});
turnInput.addEventListener('input', () => {
  turnError.textContent = '';
  turnInput.removeAttribute('aria-invalid');
  if (turnMode) turnDrafts[turnMode] = turnInput.value;
});
turnForm.addEventListener('keydown', (event) => {
  if (event.isComposing) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    closeTurnComposer({ focus: true });
  } else if (event.target === turnInput && turnMode === 'take' && event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    turnForm.requestSubmit();
  }
});

newChat.addEventListener('click', () => {
  if (!previewWorld || newChat.disabled || newChat.hidden) return;
  if (previewWorld.creator === 'school') {
    enterPreviewWorld('creator');
    return;
  }
  selectWorld(previewWorld);

  closeTurnEditors();
  history = [];
  contexts = [];
  storyId = null;
  innerSelfSelectedId = '';
  messages.replaceChildren();
  turnDrafts.take = '';
  turnDrafts.retry = '';
  error.textContent = '';
  updateStory();
  setInnerSelf(emptyInnerSelf);
  if (profile) {
    closeWorldPreview();
    openView('story', { focus: true });
  } else {
    startCreator.focus();
  }
});

turnForm.addEventListener('submit', (event) => {
  event.preventDefault();
  if (!turnMode || sending) return;

  const content = turnInput.value;
  if (turnMode === 'take' && !content.trim()) {
    turnError.textContent = 'Enter an action to take a turn.';
    turnInput.setAttribute('aria-invalid', 'true');
    turnInput.focus();
    return;
  }

  turnDrafts[turnMode] = content;
  if (turnMode === 'retry') {
    requestReply({ retry: { guidance: content.trim(), previous_reply: history.at(-1).content }, trigger: retryTurn });
  } else {
    sendTurn(content, takeTurn);
  }
});

function openTurnComposer(mode, { restore = false } = {}) {
  if (sending || !selectedWorld || (mode === 'retry' && !history.length)) return;

  closeReplyEditor();
  const opening = turnComposer.inert;
  restoredComposer = restore;
  turnMode = mode;
  const details = turnModes[mode];
  turnInputLabel.textContent = details.label;
  turnSubmit.textContent = details.submit;
  turnHelp.textContent = details.help;
  turnError.textContent = '';
  turnInput.removeAttribute('aria-invalid');
  turnInput.value = turnDrafts[mode];
  turnComposer.inert = false;
  takeTurn.setAttribute('aria-expanded', String(mode === 'take'));
  retryTurn.setAttribute('aria-expanded', String(mode === 'retry'));
  if (restore) return;
  turnInput.focus({ preventScroll: true });
  if (!opening || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    scrollToLatest();
  }
}

function closeTurnComposer({ focus = false } = {}) {
  if (!turnMode) return;

  const trigger = turnMode === 'take' ? takeTurn : retryTurn;
  turnMode = undefined;
  takeTurn.setAttribute('aria-expanded', 'false');
  retryTurn.setAttribute('aria-expanded', 'false');
  if (focus) {
    trigger.focus({ preventScroll: true });
    revealWithin(scrollArea, trigger);
  }
  turnComposer.inert = true;
}

function openReplyEditor({ editDraft } = {}) {
  if (sending || !history.length) return;
  if (replyEditor) {
    closeReplyEditor({ focus: true });
    return;
  }

  closeTurnComposer();
  const content = messages.lastElementChild.querySelector('.assistant .message-content');
  const form = document.createElement('form');
  form.className = 'message-edit';

  const input = document.createElement('textarea');
  input.id = 'message-edit-input';
  input.className = 'message-edit-input';
  input.rows = 4;
  const originalText = history.at(-1).content;
  input.value = editDraft ?? originalText;
  input.setAttribute('aria-label', 'Narrator’s reply');

  const validation = document.createElement('p');
  validation.id = 'message-edit-error';
  validation.className = 'error';
  validation.setAttribute('role', 'alert');
  input.setAttribute('aria-describedby', validation.id);

  const actions = document.createElement('div');
  actions.className = 'message-edit-actions';

  const cancel = document.createElement('button');
  cancel.id = 'message-edit-cancel';
  cancel.type = 'button';
  cancel.className = 'secondary-button';
  cancel.textContent = 'Cancel';

  const save = document.createElement('button');
  save.id = 'message-edit-save';
  save.type = 'submit';
  save.className = 'primary-button';
  save.textContent = 'Save changes';

  actions.append(cancel, save);
  form.append(input, validation, actions);
  content.hidden = true;
  content.after(form);
  replyEditor = { content, form, input };
  editTurn.setAttribute('aria-pressed', 'true');

  input.addEventListener('input', () => {
    validation.textContent = '';
    input.removeAttribute('aria-invalid');
  });
  cancel.addEventListener('click', () => closeReplyEditor({ focus: true }));
  form.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.isComposing) return;
    event.preventDefault();
    closeReplyEditor({ focus: true });
  });
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (sending) return;
    if (!input.value.trim()) {
      validation.textContent = 'Enter the narrator’s reply.';
      input.setAttribute('aria-invalid', 'true');
      input.focus();
      return;
    }
    if (originalText === input.value) {
      closeReplyEditor({ focus: true });
      return;
    }

    closeReplyEditor();
    const edited = { role: 'assistant', content: input.value };
    const visibility = history.at(-1).gm_public;
    if (visibility) {
      const publicReply = visibility.reply && input.value.endsWith(`\n\n${visibility.reply}`) ? visibility.reply : '';
      edited.gm_public = { ...visibility, reply: publicReply };
    }
    const reply = replaceLastReply(edited);
    const context = contexts.at(-1);
    if (context) {
      context.edited = true;
      context.edit_usage = null;
    }
    updateStory();
    refreshEditedMemories();
    scrollToLatest(reply);
  });

  if (editDraft === undefined) {
    input.focus({ preventScroll: true });
    revealWithin(scrollArea, input);
  }
}

function closeReplyEditor({ focus = false } = {}) {
  if (!replyEditor) return;

  replyEditor.content.hidden = false;
  replyEditor.form.remove();
  replyEditor = undefined;
  editTurn.setAttribute('aria-pressed', 'false');
  if (focus) editTurn.focus();
}

function closeTurnEditors() {
  closeTurnComposer();
  closeReplyEditor();
}

function beginOpeningTurn() {
  if (!profile || history.length) return;
  const opening = activeSchoolSave
    ? `Begin the adventure at ${profile.schoolName}.`
    : 'Begin the adventure at my starting location.';
  return sendTurn(opening, beginAdventure);
}

function sendTurn(content, trigger) {
  if (sending || !selectedWorld || !content.trim()) return;
  return requestReply({ userMessage: { role: 'user', content }, trigger });
}

async function requestReply({ userMessage, retry, trigger }) {
  closeTurnEditors();
  sending = true;
  error.textContent = '';
  const turn = retry ? messages.lastElementChild : appendTurn(userMessage, history.length / 2 + 1);
  const previousReply = retry ? history.at(-1).content : '';
  let reply = retry ? turn.querySelector('.assistant') : null;
  let streamedText;
  pending.textContent = retry ? 'The narrator is rewriting the last reply…' : 'The narrator is writing…';
  updateTurnActions();
  scrollToLatest();

  let failed = false;
  try {
    const conversation = retry ? history.slice(0, -1) : [...history, userMessage];
    const payload = {
      messages: conversation,
      settings: getNarrationSettings(),
      story_id: getStoryId(),
      world_id: selectedWorld.id,
    };
    if (profile && !activeSchoolSave) payload.character = profile.character;
    if (retry) payload.retry = retry;

    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
      body: JSON.stringify(payload),
    });
    const result = await readNarratorReply(response, (event) => {
      const follow = isNearLatest();
      if (event.type === 'finalizing') {
        pending.textContent = 'Finalizing the turn…';
      } else {
        if (!streamedText) {
          if (reply) reply.setAttribute('aria-busy', 'true');
          else reply = appendMessage(turn, { role: 'assistant', content: '' }, { streaming: true });
          reply.dataset.streaming = '';
          streamedText = document.createTextNode('');
          reply.querySelector('.message-content').replaceChildren(streamedText);
          pending.textContent = '';
        }
        streamedText.appendData(event.text);
      }
      if (follow) scrollToLatest();
    });
    if (!isMessage(result?.message, 'assistant')) {
      throw new Error('The chat service returned an empty reply. Try sending again.');
    }

    const context = normalizeContext(result.context);
    const follow = isNearLatest();
    turnDrafts.retry = '';
    if (retry) {
      replaceLastReply(result.message);
      contexts[contexts.length - 1] = context;
    } else {
      history.push(userMessage, result.message);
      contexts.push(context);
      if (trigger === takeTurn) turnDrafts.take = '';
      if (reply) reply.querySelector('.message-content').textContent = result.message.content;
      else appendMessage(turn, result.message);
    }
    updateStory();
    setInnerSelf(normalizeInnerSelf(result.inner_self));
    pending.textContent = '';
    if (follow) scrollToLatest();
  } catch (failure) {
    failed = true;
    if (retry) {
      if (streamedText) reply.querySelector('.message-content').textContent = previousReply;
    } else {
      turn.remove();
    }
    emptyState.hidden = history.length > 0;
    error.textContent = failure instanceof TypeError
      ? 'Couldn’t reach the chat service. Check your connection and try again.'
      : failure.message;
  } finally {
    if (streamedText) {
      delete reply.dataset.streaming;
      reply.removeAttribute('aria-busy');
    }
    sending = false;
    pending.textContent = '';
    updateTurnActions();
    if (contextDialog.open && contextUsageDetails.open) loadRecordedUsage();
    if (!storyView.hidden && !contextDialog.open && document.activeElement === document.body) {
      if (failed && (trigger === takeTurn || trigger === retryTurn)) {
        openTurnComposer(retry ? 'retry' : 'take');
      } else {
        (trigger.hidden ? takeTurn : trigger).focus({ preventScroll: true });
      }
    }
  }
}

async function readNarratorReply(response, onProgress) {
  const isStream = response.headers.get('content-type')?.includes('application/x-ndjson');
  if (!response.ok || !isStream) {
    const result = await response.json().catch(() => null);
    if (response.ok) return result;
    const details = typeof result?.error === 'string' ? result.error : '';
    throw new Error(details || 'The chat service could not reply. Try sending again.');
  }

  const interrupted = 'The narrator’s reply was interrupted. Try sending again.';
  if (!response.body) throw new Error(interrupted);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read().catch(() => { throw new Error(interrupted); });
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = done ? '' : lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        let event;
        try {
          event = JSON.parse(line);
        } catch {
          throw new Error(interrupted);
        }
        if (event?.type === 'done') return event;
        if (event?.type === 'error') {
          throw new Error(typeof event.error === 'string' && event.error ? event.error : interrupted);
        }
        if ((event?.type === 'delta' && typeof event.text === 'string' && event.text) || event?.type === 'finalizing') {
          onProgress(event);
        }
      }
      if (done) throw new Error(interrupted);
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function replaceLastReply(reply) {
  history[history.length - 1] = reply;
  const element = messages.lastElementChild.querySelector('.assistant');
  element.querySelector('.message-content').textContent = reply.content;
  return element;
}

function normalizeInnerSelf(value) {
  if (!['ready', 'partial', 'unavailable'].includes(value?.status) || !Array.isArray(value.characters)) {
    return null;
  }
  if (!value.characters.every((character) => ['id', 'name', 'yaml'].every((key) =>
    typeof character?.[key] === 'string' && character[key].trim()))) {
    return null;
  }
  if (new Set(value.characters.map(({ id }) => id)).size !== value.characters.length) return null;
  const sceneMemories = Array.isArray(value.scene_memories)
    ? value.scene_memories.filter((memory) => Number.isSafeInteger(memory?.start_turn)
      && memory.start_turn > 0 && Number.isSafeInteger(memory.end_turn) && memory.end_turn >= memory.start_turn
      && typeof memory.summary === 'string' && memory.summary.trim())
    : [];
  return { ...value, scene_memories: sceneMemories };
}

function setInnerSelf(value) {
  ++innerSelfRevision;
  innerSelf = value;
  innerSelfLoading = false;
  sceneMemoryRecoveryError = '';
  renderInnerSelf();
  if (!innerSelf && (innerSelfPanel.open || sceneMemoriesPanel.open)) loadInnerSelf();
}

async function loadInnerSelf(refresh = false, { resume = false } = {}) {
  if (!selectedWorld) return;
  const revision = ++innerSelfRevision;
  if (refresh || resume) innerSelf = null;
  innerSelfLoading = true;
  renderInnerSelf();

  let result;
  let usage;
  try {
    const payload = { story_id: getStoryId(), messages: history, world_id: selectedWorld.id };
    if (refresh || resume) {
      if (refresh) payload.refresh = true;
      if (resume) payload.resume = true;
      payload.settings = getNarrationSettings();
      if (profile && !activeSchoolSave) payload.character = profile.character;
    }
    const response = await fetch('/api/inner-self', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (response.ok) {
      const body = await response.json();
      result = normalizeInnerSelf(body);
      if (refresh) usage = normalizeCallUsage(body.usage);
    }
  } catch {
    // A memory request can fail independently of the story.
  }

  if (revision === innerSelfRevision) {
    setInnerSelf(result ?? innerSelf ?? { status: 'unavailable', characters: [], scene_memory_status: 'unavailable' });
    const context = contexts.at(-1);
    if (refresh && context && usage) {
      context.edit_usage = usage;
      saveStory();
      if (contextDialog.open) renderContextReport();
    }
    if (refresh && contextDialog.open && contextUsageDetails.open) loadRecordedUsage();
  }
}

async function refreshEditedMemories() {
  sending = true;
  pending.textContent = 'Updating Inner Self memories…';
  updateTurnActions();
  try {
    await loadInnerSelf(true);
  } finally {
    sending = false;
    pending.textContent = '';
    updateTurnActions();
    if (!storyView.hidden && !contextDialog.open && document.activeElement === document.body) {
      editTurn.focus({ preventScroll: true });
    }
  }
}

function firstMissingSceneMemoryEnd() {
  if (!innerSelf) return 0;
  const savedEnds = new Set((innerSelf.scene_memories ?? []).map((memory) => memory.end_turn));
  for (let end = sceneMemoryInterval; end <= history.length / 2; end += sceneMemoryInterval) {
    if (!savedEnds.has(end)) return end;
  }
  return 0;
}

async function recoverSceneMemory() {
  const endTurn = firstMissingSceneMemoryEnd();
  if (!endTurn || innerSelfLoading || recoverSceneMemoryButton.disabled) return;

  const restoreFocus = document.activeElement === recoverSceneMemoryButton;
  recoveringSceneMemoryEnd = endTurn;
  sceneMemoryRecoveryError = '';
  sending = true;
  updateTurnActions();
  renderSceneMemories();
  try {
    const response = await fetch('/api/inner-self/recover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        story_id: getStoryId(), world_id: selectedWorld.id, messages: history, end_turn: endTurn,
        settings: { scene_memory_words: sceneMemoryWordsControl.valueAsNumber },
      }),
    });
    const result = await response.json().catch(() => null);
    const report = normalizeInnerSelf(result);
    if (!response.ok || !report?.scene_memories.some((memory) => memory.end_turn === endTurn)) {
      throw new Error(typeof result?.error === 'string' ? result.error : 'Couldn’t save the scene summary. Try again.');
    }
    setInnerSelf(report);
  } catch (failure) {
    sceneMemoryRecoveryError = failure instanceof TypeError ? 'Couldn’t reach Step One. Try again.' : failure.message;
  } finally {
    recoveringSceneMemoryEnd = 0;
    sending = false;
    updateTurnActions();
    renderSceneMemories();
    if (contextDialog.open && contextUsageDetails.open) loadRecordedUsage();
    if (restoreFocus && document.activeElement === document.body && !storyView.hidden
      && !plotSidebar.inert && sceneMemoriesPanel.open) {
      const target = recoverSceneMemoryButton.hidden ? sceneMemoriesPanel.querySelector('summary') : recoverSceneMemoryButton;
      target.focus({ preventScroll: true });
    }
  }
}

function renderInnerSelf() {
  const characters = innerSelf?.characters ?? [];
  innerSelfCount.hidden = characters.length === 0;
  innerSelfCount.textContent = `${numberFormat.format(characters.length)} ${characters.length === 1 ? 'character' : 'characters'}`;
  innerSelfMemories.hidden = characters.length === 0;
  innerSelfCharacter.replaceChildren(...characters.map(({ name, id }) => new Option(name, id)));
  if (characters.some(({ id }) => id === innerSelfSelectedId)) {
    innerSelfCharacter.value = innerSelfSelectedId;
  } else if (characters.length) {
    innerSelfSelectedId = innerSelfCharacter.value;
  }
  innerSelfStatus.textContent = '';
  if (!innerSelf) {
    innerSelfStatus.textContent = 'Loading memories…';
  } else if (innerSelf.status === 'partial') {
    innerSelfStatus.textContent = 'Some memories couldn’t be updated for this turn.';
  } else if (innerSelf.status === 'unavailable') {
    innerSelfStatus.textContent = characters.length
      ? 'Inner Self couldn’t update this turn. Showing saved memories.'
      : 'Memories are unavailable right now.';
  } else if (!characters.length) {
    innerSelfStatus.textContent = 'No character memories yet.';
  }
  renderSelectedMemory();
  renderSceneMemories();
}

function renderSceneMemories() {
  const memories = innerSelf?.scene_memories ?? [];
  const items = [...memories].reverse().map(({ start_turn, end_turn, summary }) => {
    const item = document.createElement('li');
    const range = document.createElement('strong');
    range.textContent = `Turns ${start_turn}–${end_turn}`;
    const description = document.createElement('p');
    description.textContent = summary;
    item.append(range, description);
    return item;
  });
  sceneMemoriesList.hidden = items.length === 0;
  sceneMemoriesList.replaceChildren(...items);
  sceneMemoryCount.hidden = items.length === 0;
  sceneMemoryCount.textContent = items.length ? `${numberFormat.format(items.length)} saved` : '';

  const missingEnd = recoveringSceneMemoryEnd || firstMissingSceneMemoryEnd();
  const missingRange = `${missingEnd - sceneMemoryInterval + 1}–${missingEnd}`;
  recoverSceneMemoryButton.hidden = missingEnd === 0;
  if (missingEnd) {
    recoverSceneMemoryButton.textContent = recoveringSceneMemoryEnd ? 'Generating summary…' : `Generate turns ${missingRange}`;
  }
  if (recoveringSceneMemoryEnd) {
    sceneMemoriesStatus.textContent = `Generating a summary for turns ${missingRange}…`;
  } else if (sceneMemoryRecoveryError) {
    sceneMemoriesStatus.textContent = sceneMemoryRecoveryError;
  } else if (!innerSelf) {
    sceneMemoriesStatus.textContent = 'Loading scene memories…';
  } else if (missingEnd) {
    sceneMemoriesStatus.textContent = `A summary is missing for turns ${missingRange}.`;
  } else if (innerSelf.scene_memory_status === 'unavailable') {
    sceneMemoriesStatus.textContent = 'The latest scene memory is unavailable.';
  } else {
    sceneMemoriesStatus.textContent = items.length ? '' : 'A scene memory is saved after every five completed turns.';
  }
}

function renderSelectedMemory() {
  const character = innerSelf?.characters.find(({ id }) => id === innerSelfCharacter.value);
  innerSelfYaml.textContent = character?.yaml ?? '';
  innerSelfCopyStatus.textContent = '';
}

function updatePlotCard() {
  if (activeSchoolSave) {
    storyHeading.textContent = profile.character.name;
    plotReady = renderSchoolPlot(storyPlot, selectedWorld.id, profile);
    return;
  }
  plotReady = null;
  storyHeading.textContent = profile?.labels.name ?? 'Story';
  renderPlotEssentials(storyPlot, profile?.labels);
}

function setPlotSidebarOpen(open) {
  if (!open) {
    cancelSidebarReveal();
    if (plotSidebar.contains(document.activeElement)) togglePlotSidebar.focus({ preventScroll: true });
  }
  plotSidebar.inert = !open;
  storyLayout.classList.toggle('is-sidebar-collapsed', !open);
  togglePlotSidebar.setAttribute('aria-expanded', String(open));
  togglePlotSidebar.textContent = open ? 'Hide sidebar' : 'Show sidebar';
}

function cancelSidebarReveal() {
  cancelAnimationFrame(sidebarRevealFrame);
}

function followSidebarDisclosure(event) {
  const summary = event.target.closest('summary');
  const section = summary?.parentElement;
  if (event.defaultPrevented || section?.localName !== 'details') return;

  cancelSidebarReveal();
  if (section.open) return;

  // Follow the native disclosure after the summary's click toggles it.
  const duration = Number(getComputedStyle(plotSidebar).getPropertyValue('--sidebar-disclosure-ms'));
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const behavior = duration || reducedMotion ? 'instant' : 'smooth';
  let finish;
  function reveal(now) {
    if (!section.open || !summary.getClientRects().length || plotSidebar.inert || storyView.hidden) return;

    finish ??= now + duration;
    const padding = 12;
    const top = plotSidebar.getBoundingClientRect().top + plotSidebar.clientTop;
    const bottom = top + plotSidebar.clientHeight;
    // For a long section, stop with its heading still visible.
    const distance = Math.min(
      section.getBoundingClientRect().bottom - bottom + padding,
      summary.getBoundingClientRect().top - top - padding,
    );
    if (distance > 0.5) plotSidebar.scrollBy({ top: distance, behavior });
    if (now < finish) sidebarRevealFrame = requestAnimationFrame(reveal);
  }

  sidebarRevealFrame = requestAnimationFrame(reveal);
}

function getNarrationSettings() {
  return {
    reply_length: replyLengthControl.value,
    context_tokens: contextTokensControl.valueAsNumber,
    thought_words: thoughtWordsControl.valueAsNumber,
    scene_memory_words: sceneMemoryWordsControl.valueAsNumber,
  };
}

function initNarrationRange(control, unit, setting, savedValue) {
  const minimum = Number(control.min);
  if (Number.isInteger(savedValue) && savedValue >= minimum && savedValue <= Number(control.max)
    && (savedValue - minimum) % Number(control.step) === 0) {
    control.valueAsNumber = savedValue;
  }
  const output = document.querySelector(`#${control.id}-value`);
  function render() {
    const label = `${numberFormat.format(control.valueAsNumber)} ${unit}`;
    output.value = label;
    control.setAttribute('aria-valuetext', label);
  }
  render();
  control.addEventListener('input', () => {
    render();
    saveNarrationPreference(setting, control.valueAsNumber);
  });
}

async function loadWorlds() {
  const resume = pendingView;
  const retryFocused = document.activeElement === retryWorlds;
  retryWorlds.hidden = true;
  worldStatus.hidden = false;
  worldStatus.textContent = 'Loading worlds…';
  try {
    const response = await fetch('/api/worlds');
    if (!response.ok) throw new Error('Worlds unavailable');
    const { worlds } = await response.json();
    if (!Array.isArray(worlds) || worlds.some((world) =>
      typeof world?.id !== 'string' || !worldIdPattern.test(world.id) ||
      typeof world.name !== 'string' || !world.name.trim() || typeof world.description !== 'string') ||
      new Set(worlds.map(({ id }) => id)).size !== worlds.length) {
      throw new Error('Invalid worlds');
    }

    const savedWorld = resume?.worldId ?? readSession(selectedWorldKey);
    const hasLegacySave = Boolean(loadProfile(legacyWorldId) || loadStory(legacyWorldId).history.length);
    const world = worlds.find(({ id }) => id === savedWorld)
      ?? (hasLegacySave && worlds.find(({ id }) => id === legacyWorldId));
    worldGallery.setWorlds(worlds, resume?.galleryWorldId ?? world?.id);
    if (world) {
      selectWorld(world);
      if (world.creator === 'school') {
        const restoringStory = resume?.view === 'story' && pendingView === resume && selectedWorld === world;
        const load = restoreSchoolAdventure(world, restoringStory ? resume.storyId : undefined);
        if (restoringStory) await load;
      }
    }
    worldStatus.textContent = worlds.length ? '' : 'No worlds are available.';
    worldStatus.hidden = worlds.length > 0;
    if (resume && pendingView === resume) {
      const matchesWorld = world && (!resume.worldId || resume.worldId === world.id);
      if (resume.view === 'landing' || !matchesWorld || !openView(resume.view, { resume })) {
        const section = getLandingSection(window.location.hash);
        openView('landing', { section, resume: resume.view === 'landing' ? resume : null });
        const preview = resume.view === 'landing' && worlds.find(({ id }) => id === resume.previewWorldId);
        const poster = preview && document.querySelector(`#world-list button[data-world-id="${preview.id}"]`);
        if (poster) openWorldPreview(preview, poster);
      }
    }
    if (retryFocused && document.activeElement === document.body) {
      document.querySelector('#world-title').focus({ preventScroll: true });
    }
  } catch {
    if (!restoreViewStatus.hidden) {
      openView('landing', { remember: false });
      worldSection.scrollIntoView();
    }
    worldStatus.textContent = 'Couldn’t load worlds.';
    worldStatus.hidden = false;
    retryWorlds.hidden = false;
    if (retryFocused && document.activeElement === document.body) retryWorlds.focus();
  }
}

function selectWorld(world) {
  if (sending) return;
  if (selectedWorld?.id !== world.id) {
    if (selectedWorld) worldSaves.set(selectedWorld.id, { history, contexts, storyId, profile, activeSchoolSave });
    selectedWorld = world;
    ({ history, contexts, storyId, profile, activeSchoolSave = null } = worldSaves.get(world.id)
      ?? (world.creator === 'school' ? { history: [], contexts: [], storyId: null, profile: null }
        : { ...loadStory(world.id), profile: loadProfile(world.id) }));
    saveSession(selectedWorldKey, world.id);
    creator.setWorld(world.id, profile?.character, world.creator);
    renderActiveAdventure();
  }

  creatorWorldName.textContent = world.name;
  storyWorldName.textContent = world.name;
}

function renderActiveAdventure() {
  closeTurnEditors();
  messages.replaceChildren();
  for (let index = 0; index < history.length; index += 2) {
    const turn = appendTurn(history[index], index / 2 + 1);
    appendMessage(turn, history[index + 1]);
  }
  emptyState.hidden = history.length > 0;
  turnDrafts.take = '';
  turnDrafts.retry = '';
  error.textContent = '';
  innerSelfPanel.open = false;
  sceneMemoriesPanel.open = false;
  innerSelfSelectedId = '';
  setInnerSelf(history.length ? null : emptyInnerSelf);
  updatePlotCard();
  updateTurnActions();
}

function activateSchoolAdventure(save) {
  storyId = save.id;
  history = save.messages;
  contexts = save.contexts.map(normalizeContext);
  profile = { character: save.character, schoolName: save.school_name };
  activeSchoolSave = { revision: save.revision, dirtyFrom: null, pending: false, failure: null };
  saveSession(worldStorageKey(activeSchoolSaveKey, selectedWorld.id), storyId);
  renderActiveAdventure();
}

async function createSchoolAdventure(character) {
  const world = selectedWorld;
  const save = await schoolAdventures.create(world.id, character);
  if (selectedWorld !== world || characterForm.hidden) return;
  activateSchoolAdventure(save);
  openView('story', { focus: true });
  beginOpeningTurn();
}

async function restoreSchoolAdventure(world, id = readSession(worldStorageKey(activeSchoolSaveKey, world.id))) {
  if (typeof id !== 'string' || !storyIdPattern.test(id)) return;
  try {
    const save = await schoolAdventures.load(world.id, id);
    if (selectedWorld === world && !storyId && characterForm.hidden) activateSchoolAdventure(save);
  } catch {
    // The Worlds preview can still list and open available saves.
  }
}

function openWorldPreview(world, trigger) {
  previewWorld = world;
  previewTrigger = trigger;
  selectedWorldName.textContent = world.name;
  previewDescription.textContent = world.description;
  previewStatus.textContent = '';
  worldSaveList.replaceChildren();
  worldSaveList.hidden = true;
  worldSaveStatus.textContent = '';
  previewSaves = null;
  previewSaveError = false;
  setWorldArtwork(previewArtwork, world);
  updatePreviewActions();
  worldPreview.showModal();
  worldPreview.scrollTop = 0;
  if (world.creator === 'school') loadPreviewSaves();
}

function closeWorldPreview({ restoreFocus = false } = {}) {
  if (!worldPreview.open) return;
  const trigger = previewTrigger;
  quickstartRequest?.abort();
  quickstartRequest = undefined;
  previewSaveRequest?.abort();
  previewSaveRequest = undefined;
  previewWorld = undefined;
  previewTrigger = undefined;
  worldPreview.close();
  if (restoreFocus) trigger?.focus({ preventScroll: true });
}

function updatePreviewActions() {
  if (!previewWorld) return;
  const blocked = adventureSwitchBlocked() || Boolean(quickstartRequest || previewSaveRequest);
  if (previewWorld.creator === 'school') {
    const hasSaves = Boolean(previewSaves?.length);
    quickstart.hidden = true;
    startCreator.hidden = hasSaves;
    resumeStory.hidden = !hasSaves && !previewSaveError;
    resumeStory.textContent = previewSaveError ? 'Retry loading saves' : 'Resume story';
    newChat.hidden = !hasSaves;
    for (const button of [startCreator, resumeStory, newChat, ...worldSaveList.querySelectorAll('button')]) {
      button.disabled = blocked;
    }
    return;
  }
  startCreator.hidden = false;
  resumeStory.textContent = 'Resume story';
  const save = selectedWorld?.id === previewWorld.id ? { profile, history }
    : worldSaves.get(previewWorld.id) ?? { ...loadStory(previewWorld.id), profile: loadProfile(previewWorld.id) };
  const hasSave = Boolean(save.profile || save.history.length);
  quickstart.hidden = hasSave;
  resumeStory.hidden = newChat.hidden = !hasSave;
  for (const button of [startCreator, quickstart, resumeStory, newChat]) {
    button.disabled = blocked;
  }
}

function enterPreviewWorld(view) {
  if (!previewWorld || adventureSwitchBlocked() || quickstartRequest || previewSaveRequest) return;
  selectWorld(previewWorld);
  closeWorldPreview();
  openView(view, { focus: true });
}

async function loadPreviewSaves() {
  const world = previewWorld;
  const request = new AbortController();
  previewSaveRequest = request;
  previewSaveError = false;
  worldSaveStatus.textContent = 'Loading saved adventures…';
  updatePreviewActions();
  try {
    const result = await schoolAdventures.list(world.id, request.signal);
    if (request.signal.aborted) return;
    previewSaves = result.saves;
    worldSaveStatus.textContent = '';
  } catch (failure) {
    if (request.signal.aborted) return;
    previewSaveError = true;
    worldSaveStatus.textContent = failure.message;
  } finally {
    if (previewSaveRequest === request) {
      previewSaveRequest = undefined;
      updatePreviewActions();
    }
  }
}

async function resumeSchoolAdventure(id) {
  if (!previewWorld || adventureSwitchBlocked() || previewSaveRequest) return;
  const world = previewWorld;
  const request = new AbortController();
  previewSaveRequest = request;
  worldSaveStatus.textContent = 'Opening adventure…';
  updatePreviewActions();
  try {
    const save = await schoolAdventures.load(world.id, id, request.signal);
    if (request.signal.aborted) return;
    selectWorld(world);
    activateSchoolAdventure(save);
    closeWorldPreview();
    openView('story', { focus: true });
  } catch (failure) {
    if (!request.signal.aborted) worldSaveStatus.textContent = failure.message;
  } finally {
    if (previewSaveRequest === request) {
      previewSaveRequest = undefined;
      updatePreviewActions();
    }
  }
}

function adventureSwitchBlocked() {
  return sending || Boolean(activeSchoolSave?.pending)
    || Boolean(activeSchoolSave?.failure && activeSchoolSave.failure.status !== 409);
}

async function startPreviewQuickstart() {
  if (!previewWorld || quickstart.disabled || quickstart.hidden) return;
  const request = new AbortController();
  quickstartRequest = request;
  previewClose.focus();
  previewStatus.textContent = 'Loading character options…';
  selectWorld(previewWorld);
  updatePreviewActions();
  try {
    await creator.startQuickstart(request.signal);
  } catch (error) {
    if (!request.signal.aborted) previewStatus.textContent = error.message;
  } finally {
    if (quickstartRequest === request) {
      quickstartRequest = undefined;
      updatePreviewActions();
    }
  }
}

function getLandingSection(hash) {
  return landingLinks.some((link) => link.hash === hash) ? document.getElementById(hash.slice(1)) : null;
}

function initializeView() {
  const section = getLandingSection(window.location.hash);
  const saved = readSession(viewKey);
  if (section) {
    if (saved?.view === 'landing' && saved.section === section.id) pendingView = saved;
  } else if (['landing', 'story', 'creator'].includes(saved?.view)) {
    pendingView = saved;
  } else {
    const worldId = readSession(selectedWorldKey);
    if (worldId || loadProfile(legacyWorldId) || loadStory(legacyWorldId).history.length) {
      pendingView = { view: 'story', worldId: worldId || legacyWorldId };
    }
  }

  if (pendingView && pendingView.view !== 'landing') {
    creatorView.hidden = true;
    restoreViewStatus.hidden = false;
    restoreViewStatus.textContent = pendingView.view === 'story' ? 'Reopening your story…' : 'Reopening the character creator…';
  } else {
    openView('landing', { section, remember: false });
  }
}

function rememberView() {
  if (pendingView) return;
  const state = { view: currentView, worldId: selectedWorld?.id };
  if (currentView === 'story') {
    Object.assign(state, {
      storyId, scrollTop: scrollArea.scrollTop, atLatest: isNearLatest(), sidebarScrollTop: plotSidebar.scrollTop,
      innerSelfOpen: innerSelfPanel.open, sceneMemoriesOpen: sceneMemoriesPanel.open, innerSelfSelectedId,
      turnCount: history.length / 2, revision: activeSchoolSave?.revision ?? null, turnMode,
      drafts: turnDrafts, editDraft: replyEditor?.input.value,
    });
  } else if (currentView === 'landing') {
    Object.assign(state, {
      section: getLandingSection(window.location.hash)?.id,
      scrollTop: window.scrollY,
      galleryWorldId: document.querySelector('#world-list [data-active="true"] button')?.dataset.worldId,
      previewWorldId: previewWorld?.id,
    });
  }
  if (!saveSession(viewKey, state) && currentView === 'story') {
    delete state.drafts;
    delete state.editDraft;
    saveSession(viewKey, state);
  }
}

function restoreStoryView(resume) {
  const sameStory = resume?.worldId === selectedWorld.id && (resume.storyId === undefined || resume.storyId === storyId);
  if (sameStory) {
    innerSelfPanel.open = resume.innerSelfOpen === true;
    sceneMemoriesPanel.open = resume.sceneMemoriesOpen === true;
    if (typeof resume.innerSelfSelectedId === 'string') innerSelfSelectedId = resume.innerSelfSelectedId;
    if (resume.turnCount === history.length / 2 && resume.revision === (activeSchoolSave?.revision ?? null)) {
      for (const mode of Object.keys(turnDrafts)) {
        if (typeof resume.drafts?.[mode] === 'string') turnDrafts[mode] = resume.drafts[mode];
      }
      if (typeof resume.editDraft === 'string' && history.length) {
        openReplyEditor({ editDraft: resume.editDraft });
      } else if (Object.hasOwn(turnModes, resume.turnMode)) {
        openTurnComposer(resume.turnMode, { restore: true });
      }
    }
  }
  const memoryReady = !innerSelf && !innerSelfLoading ? loadInnerSelf(false, { resume: true }) : null;
  if (sameStory && !resume.atLatest && Number.isFinite(resume.scrollTop)) {
    scrollArea.scrollTop = resume.scrollTop;
  } else {
    scrollToLatest();
  }
  if (sameStory && Number.isFinite(resume.sidebarScrollTop)) {
    plotSidebar.scrollTop = resume.sidebarScrollTop;
    const initialScroll = plotSidebar.scrollTop;
    const world = selectedWorld;
    const adventure = storyId;
    Promise.allSettled([plotReady, memoryReady]).then(() => {
      if (currentView === 'story' && selectedWorld === world && storyId === adventure && plotSidebar.scrollTop === initialScroll) {
        plotSidebar.scrollTop = resume.sidebarScrollTop;
      }
    });
  }
}

function openView(view, { focus = false, section = null, resume = null, remember = true } = {}) {
  const inStory = view === 'story';
  if (view !== 'landing' && !selectedWorld) return false;
  if (inStory && !profile && !history.length) return false;

  if (remember) pendingView = null;
  currentView = view;
  restoreViewStatus.hidden = true;
  if (!inStory) closeTurnEditors();
  creatorView.hidden = inStory;
  storyView.hidden = !inStory;
  const draft = view === 'creator' && resume ? readSession(worldStorageKey(creatorDraftKey, selectedWorld.id)) : null;
  creator.showWizard(view === 'creator', { draft });

  showHome.setAttribute('aria-current', view === 'landing' && !section ? 'page' : 'false');
  showCreator.setAttribute('aria-current', view === 'creator' ? 'page' : 'false');
  showStory.setAttribute('aria-current', inStory ? 'page' : 'false');
  for (const link of landingLinks.filter((link) => link.closest('nav'))) {
    link.setAttribute('aria-current', section && link.hash === '#' + section.id ? 'location' : 'false');
  }

  if (section !== getLandingSection(window.location.hash)) {
    const url = new URL(window.location.href);
    url.hash = section?.id ?? '';
    window.history.replaceState(window.history.state, '', url);
  }

  if (view === 'landing' && Number.isFinite(resume?.scrollTop)) {
    window.scrollTo({ top: resume.scrollTop, behavior: 'instant' });
  } else if (section) {
    const heading = document.getElementById(section.getAttribute('aria-labelledby'));
    if (focus) heading?.focus({ preventScroll: true });
    section.scrollIntoView();
  } else if (inStory) {
    if (focus) {
      storyHeading.focus({ preventScroll: true });
      window.scrollTo(0, 0);
    }
    restoreStoryView(resume);
  } else if (focus) {
    creator.focusCurrent();
  }
  if (remember) rememberView();
  return true;
}

function isMessage(message, role) {
  return message?.role === role && typeof message.content === 'string' && message.content.trim().length > 0;
}

function worldStorageKey(key, worldId) {
  return worldId === legacyWorldId ? key : `${key}.${worldId}`;
}

function loadStory(worldId) {
  const saved = readSession(worldStorageKey(historyKey, worldId));
  const history = Array.isArray(saved) ? saved : saved?.history;
  if (Array.isArray(history) && history.length % 2 === 0
    && history.every((message, index) => isMessage(message, index % 2 === 0 ? 'user' : 'assistant'))) {
    const turnCount = history.length / 2;
    const contexts = Array.from({ length: turnCount }, (_, index) => {
      const context = Array.isArray(saved?.contexts)
        ? saved.contexts[index]
        : index === turnCount - 1 && saved?.context;
      return normalizeContext(context);
    });
    const storyId = typeof saved?.story_id === 'string' && storyIdPattern.test(saved.story_id) ? saved.story_id : null;
    return { history, contexts, storyId };
  }
  return { history: [], contexts: [], storyId: null };
}

function getStoryId() {
  if (!storyId) {
    storyId = crypto.randomUUID();
    saveStory();
  }
  return storyId;
}

function saveStory(fromTurn = Math.max(0, contexts.length - 1)) {
  if (activeSchoolSave) {
    activeSchoolSave.dirtyFrom = Math.min(activeSchoolSave.dirtyFrom ?? fromTurn, fromTurn);
    flushSchoolSave();
    return;
  }
  const key = worldStorageKey(historyKey, selectedWorld.id);
  if (!saveSession(key, { history, contexts, story_id: storyId })) {
    saveSession(key, { history, context: contexts.at(-1) ?? null, story_id: storyId });
  }
}

async function flushSchoolSave() {
  const save = activeSchoolSave;
  if (!save || save.pending || save.failure || save.dirtyFrom === null) return;
  const from = save.dirtyFrom;
  save.dirtyFrom = null;
  save.pending = true;
  updateTurnActions();
  try {
    const result = await schoolAdventures.update(selectedWorld.id, storyId, {
      revision: save.revision,
      from_turn: from,
      messages: history.slice(from * 2),
      contexts: contexts.slice(from),
    });
    save.revision = result.revision;
  } catch (failure) {
    save.failure = failure;
    save.dirtyFrom = Math.min(from, save.dirtyFrom ?? from);
  } finally {
    save.pending = false;
    if (save === activeSchoolSave) {
      updateTurnActions();
      if (!save.failure && save.dirtyFrom !== null) flushSchoolSave();
    }
  }
}

function updateStory(fromTurn) {
  saveStory(fromTurn);
  emptyState.hidden = history.length > 0;
  if (contextDialog.open) renderContextReport();
  updateTurnActions();
}

function normalizeContext(value) {
  if (Array.isArray(value?.writing_calls) && value.writing_calls.length) {
    const writingCalls = [];
    for (const call of value.writing_calls) {
      if (!usageLabel(call?.model) || !usageLabel(call?.label) || !['ok', 'failed'].includes(call?.status)
        || !Array.isArray(call.messages) || !call.messages.length
        || call.messages.some((message) => !['system', 'user', 'assistant'].includes(message?.role)
          || typeof message?.content !== 'string')) return null;
      writingCalls.push({
        label: call.label, model: call.model, status: call.status,
        messages: call.messages.map(({ role, content }) => ({ role, content })),
        retrieval: Object.hasOwn(retrievalLabels, call.retrieval) ? call.retrieval : null,
        recall_status: Object.hasOwn(recallStatusLabels, call.recall_status) ? call.recall_status : null,
        context_sources: Array.isArray(call.context_sources) ? call.context_sources
          .filter((source) => Object.hasOwn(contextSourceLabels, source?.kind))
          .map(({ kind, count, tokens }) => ({ kind, count: usageCount(count), tokens: usageCount(tokens) })) : null,
        history_coverage: {
          completed_turns: usageCount(call.history_coverage?.completed_turns),
          complete_captures: usageCount(call.history_coverage?.complete_captures),
        },
        prompt_tokens: usageCount(call.prompt_tokens), completion_tokens: usageCount(call.completion_tokens),
        estimated_retrieval_tokens: usageCount(call.estimated_retrieval_tokens),
        estimated_input_tokens: usageCount(call.estimated_input_tokens),
      });
    }
    return {
      writing_calls: writingCalls, retrieval_limit: usageCount(value.retrieval_limit), edited: value.edited === true,
      usage: normalizeCallUsage(value.usage), edit_usage: normalizeCallUsage(value.edit_usage),
    };
  }
  if (typeof value?.model !== 'string' || !value.model.trim() || !Array.isArray(value.sections)) {
    return null;
  }

  const ids = new Set();
  for (const section of value.sections) {
    if (!systemSectionIds.includes(section?.id) || ids.has(section.id)
      || typeof section.title !== 'string' || !section.title.trim()
      || typeof section.content !== 'string' || !section.content.trim()) {
      return null;
    }
    ids.add(section.id);
  }
  const hasPromptLayers = promptLayerIds.some((id) => ids.has(id));
  if (hasPromptLayers) {
    const tail = value.sections.slice(-promptLayerIds.length);
    if (ids.has('instructions') || !promptLayerIds.every((id, index) => tail[index]?.id === id)) return null;
  } else if (!ids.has('instructions')) {
    return null;
  }

  return {
    model: value.model,
    prompt_tokens: usageCount(value.prompt_tokens),
    completion_tokens: usageCount(value.completion_tokens),
    adventure_indices: Array.isArray(value.adventure_indices)
      ? value.adventure_indices.filter((index) => usageCount(index) !== null) : null,
    input_limit: usageCount(value.input_limit),
    retrieval_limit: usageCount(value.retrieval_limit),
    estimated_retrieval_tokens: usageCount(value.estimated_retrieval_tokens),
    estimated_input_tokens: usageCount(value.estimated_input_tokens),
    retrieval: Object.hasOwn(retrievalLabels, value.retrieval) ? value.retrieval : null,
    edited: value.edited === true,
    usage: normalizeCallUsage(value.usage),
    edit_usage: normalizeCallUsage(value.edit_usage),
    sections: value.sections.map(({ id, title, content }) => ({ id, title, content })),
  };
}

function usageCount(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function usageNumber(value) {
  return Number.isFinite(value) && value >= 0 ? value : null;
}

function usageLabel(value) {
  return typeof value === 'string' && value.trim() ? value : null;
}

function normalizeCallUsage(usage) {
  if (!usage?.totals || typeof usage.totals !== 'object' || !Array.isArray(usage.models)) return null;

  function metrics(value) {
    return {
      call_count: usageCount(value?.call_count),
      input_tokens: usageCount(value?.input_tokens),
      output_tokens: usageCount(value?.output_tokens),
      total_tokens: usageCount(value?.total_tokens),
      tokens_unreported: usageCount(value?.tokens_unreported),
      cost: usageNumber(value?.cost),
      cost_unreported: usageCount(value?.cost_unreported),
      latency_ms: usageNumber(value?.latency_ms),
    };
  }

  return {
    elapsed_ms: usageNumber(usage.elapsed_ms),
    totals: metrics(usage.totals),
    models: usage.models.map((value) => ({ ...metrics(value), model: usageLabel(value?.model) })),
    calls: Array.isArray(usage.calls) ? usage.calls.map((value) => ({
      ...metrics(value),
      kind: usageLabel(value?.kind),
      model: usageLabel(value?.model),
      requested_model: usageLabel(value?.requested_model),
      http_status: usageCount(value?.http_status),
      status: usageLabel(value?.status),
    })) : [],
    observations: Array.isArray(usage.observations) ? usage.observations.map((row) => ({
      status: usageLabel(row?.status), events: usageCount(row?.events), rejected_grants: usageCount(row?.rejected_grants),
    })) : [],
    hindsight: normalizeHindsightUsage(usage.hindsight),
  };
}

function normalizeHindsightUsage(value) {
  if (!value || typeof value !== 'object') return null;
  const hosting = value.hosting;
  return {
    operations: Array.isArray(value.operations) ? value.operations.map((operation) => ({
      kind: usageLabel(operation?.kind),
      scope: usageLabel(operation?.scope),
      status: usageLabel(operation?.status),
      latency_ms: usageNumber(operation?.latency_ms),
      documents: usageCount(operation?.documents),
    })) : [],
    totals: {
      operation_count: usageCount(value.totals?.operation_count),
      latency_ms: usageNumber(value.totals?.latency_ms),
      documents: usageCount(value.totals?.documents),
    },
    memory_model_cost: usageNumber(value.memory_model_cost),
    memory_model_cost_unreported: usageCount(value.memory_model_cost_unreported),
    hosting: Array.isArray(hosting?.profiles) ? {
      turns_last_30_days: usageCount(hosting.turns_last_30_days),
      profiles: hosting.profiles.map((profile) => ({
        name: usageLabel(profile?.name),
        compute_usd_month: usageNumber(profile?.compute_usd_month),
        extras_usd_month: usageNumber(profile?.extras_usd_month),
        extras: {
          database: usageNumber(profile?.extras?.database),
          storage: usageNumber(profile?.extras?.storage),
          transfer: usageNumber(profile?.extras?.transfer),
        },
        estimated_usd_per_1000_turns: usageNumber(profile?.estimated_usd_per_1000_turns),
      })),
    } : null,
  };
}

function renderUsage(section, usage, emptyNote) {
  const body = section.lastElementChild;
  body.replaceChildren();
  if (!usage) {
    const note = document.createElement('p');
    note.className = 'context-usage-note';
    note.textContent = emptyNote;
    body.append(note);
    return;
  }

  const formatCount = (value) => value === null ? '—' : numberFormat.format(value);
  const formatCost = (value) => value === null ? '—' : costFormat.format(value);
  const formatTime = (value) => value === null ? '—' : `${durationFormat.format(value)} ms`;
  const markIncomplete = (value, missing) => missing ? `${value} (${formatCount(missing)} unreported)` : value;
  const { totals, models, calls, elapsed_ms, hindsight } = usage;
  const summary = document.createElement('dl');
  summary.className = 'context-usage';
  const values = [
    ['Calls', formatCount(totals.call_count)],
    ['Tokens', markIncomplete(formatCount(totals.total_tokens), totals.tokens_unreported)],
    ['Input tokens', formatCount(totals.input_tokens)],
    ['Output tokens', formatCount(totals.output_tokens)],
    ['Model cost (USD)', markIncomplete(formatCost(totals.cost), totals.cost_unreported)],
    ['Combined call time', formatTime(totals.latency_ms)],
  ];
  if (elapsed_ms !== null) values.push(['Elapsed time', formatTime(elapsed_ms)]);
  for (const capture of usage.observations ?? []) {
    values.push(['Observation capture', `${capture.status ?? '—'} · ${formatCount(capture.events)} events · ${formatCount(capture.rejected_grants)} rejected grants`]);
  }
  if (hindsight) {
    values.push(['Memory model cost (USD)', markIncomplete(
      formatCost(hindsight.memory_model_cost), hindsight.memory_model_cost_unreported,
    )]);
    if (hindsight.totals.operation_count !== null) {
      values.push(
        ['Hindsight operations', formatCount(hindsight.totals.operation_count)],
        ['Hindsight documents', formatCount(hindsight.totals.documents)],
        ['Hindsight combined time', formatTime(hindsight.totals.latency_ms)],
      );
    }
  }
  for (const [label, value] of values) {
    const item = document.createElement('div');
    const term = document.createElement('dt');
    const detail = document.createElement('dd');
    term.textContent = label;
    detail.textContent = value;
    item.append(term, detail);
    summary.append(item);
  }
  body.append(summary);

  if (models.length) {
    body.append(usageTable('By model', ['Model', 'Calls', 'Tokens', 'Cost (USD)', 'Call time'], models.map((model) => [
      model.model ?? '—', formatCount(model.call_count),
      markIncomplete(formatCount(model.total_tokens), model.tokens_unreported),
      markIncomplete(formatCost(model.cost), model.cost_unreported), formatTime(model.latency_ms),
    ])));
  }
  if (calls.length) {
    body.append(usageTable('Calls', ['Call', 'Model', 'Tokens', 'Cost (USD)', 'Latency', 'Status'], calls.map((call) => [
      callKindLabels[call.kind] ?? call.kind ?? '—',
      call.model ?? (call.requested_model ? `${call.requested_model} (requested)` : '—'),
      formatCount(call.total_tokens), formatCost(call.cost), formatTime(call.latency_ms),
      call.status && call.status !== 'ok'
        ? `${call.http_status ?? 'No response'} · ${call.status.replaceAll('_', ' ')}`
        : String(call.http_status ?? 'No response'),
    ])));
  }
  if (hindsight?.operations.length) {
    const labels = { recall: 'Recall', index: 'Index', world: 'World', adventure: 'Adventure' };
    body.append(usageTable('Recent Hindsight operations', ['Operation', 'Bank', 'Documents', 'Latency', 'Status'],
      [...hindsight.operations].reverse().map(({ kind, scope, documents, latency_ms, status }) => [
        labels[kind] ?? kind ?? '—', labels[scope] ?? scope ?? '—', formatCount(documents),
        formatTime(latency_ms), status?.replaceAll('_', ' ') ?? '—',
      ])));
  }
  if (hindsight?.hosting?.profiles.length) {
    const { profiles, turns_last_30_days } = hindsight.hosting;
    body.append(usageTable('Estimated Hindsight hosting', [
      'Host', 'Compute / month', 'Configured extras / month', 'Per 1,000 turns',
    ], profiles.map((profile) => {
      const extras = [
        ['Database', profile.extras.database], ['Storage', profile.extras.storage], ['Transfer', profile.extras.transfer],
      ].filter(([, cost]) => cost !== null);
      return [
        profile.name ?? '—', formatCost(profile.compute_usd_month),
        extras.length ? extras.map(([label, cost]) => `${label} ${formatCost(cost)}`).join(' · ')
          : formatCost(profile.extras_usd_month), formatCost(profile.estimated_usd_per_1000_turns),
      ];
    })));
    const note = document.createElement('p');
    note.className = 'context-usage-note';
    note.textContent = turns_last_30_days === 0 ? 'Per-turn estimates need recorded narration.'
      : `Estimates use ${formatCount(turns_last_30_days)} narrated turns in the last 30 days.`;
    body.append(note);
  }
}

function usageTable(label, columns, rows) {
  const wrap = document.createElement('div');
  wrap.className = 'context-usage-table-wrap';
  wrap.tabIndex = 0;
  wrap.setAttribute('role', 'region');
  wrap.setAttribute('aria-label', label);
  const table = document.createElement('table');
  table.className = 'context-usage-table';
  const caption = table.createCaption();
  caption.textContent = label;
  const header = table.createTHead().insertRow();
  for (const column of columns) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = column;
    header.append(cell);
  }
  const body = table.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.insertCell().textContent = value;
  }
  wrap.append(table);
  return wrap;
}

async function loadRecordedUsage() {
  const request = ++recordedUsageRequest;
  renderUsage(contextRecordedUsage, null, 'Loading usage…');
  let usage;
  try {
    const response = await fetch('/api/usage');
    if (response.ok) usage = normalizeCallUsage(await response.json());
  } catch {
    // Recorded usage is independent of the context report.
  }
  if (request === recordedUsageRequest) renderUsage(contextRecordedUsage, usage, 'Couldn’t load recorded usage.');
}

function renderContextReport() {
  const lastContext = contexts.at(-1);
  contextEmpty.hidden = Boolean(lastContext);
  contextReport.hidden = !lastContext;
  renderUsage(contextTurnUsage, lastContext?.usage, 'No call usage recorded for this turn.');
  contextEditUsage.hidden = !lastContext?.edit_usage;
  if (lastContext?.edit_usage) renderUsage(contextEditUsage, lastContext.edit_usage);
  contextMeter.replaceChildren();
  contextLegend.replaceChildren();
  contextSections.replaceChildren();
  if (!lastContext) return;

  if (lastContext.writing_calls) {
    renderWritingCalls(lastContext);
    return;
  }

  const input = history.slice(0, -1);
  const adventure = lastContext.adventure_indices === null ? input
    : lastContext.adventure_indices.map((index) => input[index]).filter(Boolean);
  const adventureSection = {
    id: 'adventure',
    title: lastContext.adventure_indices === null ? 'Adventure' : 'Selected adventure turns',
    messages: adventure,
    estimate: Math.ceil(adventure.reduce((total, message) => total + textEncoder.encode(message.content).length, 0) / 4),
  };
  const systemSections = lastContext.sections.map((section) => ({
    ...section,
    estimate: Math.ceil(textEncoder.encode(section.content).length / 4),
  }));
  const trailingLayers = systemSections.filter((section) => promptLayerIds.includes(section.id));
  const preamble = systemSections.slice(0, systemSections.length - trailingLayers.length);
  const sections = lastContext.adventure_indices === null ? [adventureSection, ...preamble, ...trailingLayers]
    : [...preamble, adventureSection, ...trailingLayers];
  const estimatedPrompt = sections.reduce((total, section) => total + section.estimate, 0);
  contextPromptTokens.textContent = lastContext.prompt_tokens === null
    ? (lastContext.estimated_input_tokens === null ? '≈' + numberFormat.format(estimatedPrompt) : '—')
    : numberFormat.format(lastContext.prompt_tokens);
  contextCompletionTokens.textContent = lastContext.completion_tokens === null
    ? '—'
    : numberFormat.format(lastContext.completion_tokens);
  contextModel.textContent = lastContext.model;
  contextEdited.hidden = !lastContext.edited;
  contextInputLimit.parentElement.hidden = lastContext.input_limit === null;
  contextInputLimit.textContent = lastContext.input_limit === null ? '' : numberFormat.format(lastContext.input_limit);
  contextRetrievalLimit.parentElement.hidden = lastContext.retrieval_limit === null;
  contextRetrievalLimit.textContent = lastContext.retrieval_limit === null ? '' : numberFormat.format(lastContext.retrieval_limit);
  contextEstimatedRetrieval.parentElement.hidden = lastContext.estimated_retrieval_tokens === null;
  contextEstimatedRetrieval.textContent = lastContext.estimated_retrieval_tokens === null ? ''
    : '≈' + numberFormat.format(lastContext.estimated_retrieval_tokens);
  contextEstimatedInput.parentElement.hidden = lastContext.estimated_input_tokens === null;
  contextEstimatedInput.textContent = lastContext.estimated_input_tokens === null ? ''
    : '≈' + numberFormat.format(lastContext.estimated_input_tokens);
  contextRetrieval.hidden = lastContext.retrieval === null;
  contextRetrieval.textContent = retrievalLabels[lastContext.retrieval] ?? '';

  for (const section of sections) {
    const segment = document.createElement('span');
    segment.className = 'context-meter-segment';
    segment.dataset.section = section.id;
    segment.style.flexGrow = section.estimate;
    segment.title = section.title;
    contextMeter.append(segment);

    const legend = document.createElement('li');
    legend.className = 'context-legend-item';
    legend.dataset.section = section.id;
    const swatch = document.createElement('span');
    swatch.className = 'context-swatch';
    swatch.setAttribute('aria-hidden', 'true');
    legend.append(swatch, section.title);
    contextLegend.append(legend);

    const details = document.createElement('details');
    details.className = 'context-section';
    details.dataset.section = section.id;
    const summary = document.createElement('summary');
    summary.className = 'context-section-summary';
    const title = document.createElement('span');
    title.className = 'context-section-name';
    title.textContent = section.title;
    const count = document.createElement('span');
    count.className = 'context-section-estimate';
    count.textContent = '≈' + numberFormat.format(section.estimate) + ' tokens';
    summary.append(title, count);
    details.append(summary, renderContextSection(section));
    contextSections.append(details);
  }
}

function renderWritingCalls(context) {
  const calls = context.writing_calls;
  const sum = (field) => calls.every((call) => call[field] !== null)
    ? calls.reduce((total, call) => total + call[field], 0) : null;
  const counts = (value) => value === null ? '—' : numberFormat.format(value);
  contextPromptTokens.textContent = counts(sum('prompt_tokens'));
  contextCompletionTokens.textContent = counts(sum('completion_tokens'));
  contextModel.textContent = [...new Set(calls.map((call) => call.model))].join(', ');
  contextEdited.hidden = !context.edited;
  contextInputLimit.parentElement.hidden = true;
  const metrics = [
    [contextRetrievalLimit, context.retrieval_limit, ''],
    [contextEstimatedRetrieval, sum('estimated_retrieval_tokens'), '≈'],
    [contextEstimatedInput, sum('estimated_input_tokens'), '≈'],
  ];
  for (const [element, value, prefix] of metrics) {
    element.parentElement.hidden = value === null;
    element.textContent = value === null ? '' : prefix + counts(value);
  }
  contextRetrieval.hidden = true;

  for (const [index, call] of calls.entries()) {
    const details = document.createElement('details');
    details.className = 'context-section';
    const summary = document.createElement('summary');
    summary.className = 'context-section-summary';
    const label = document.createElement('span');
    label.className = 'context-section-name';
    label.textContent = `Writing call ${index + 1} · ${call.label}`;
    const model = document.createElement('span');
    model.className = 'context-section-estimate';
    model.textContent = call.status === 'failed' ? 'Failed' : call.model;
    summary.append(label, model);
    const input = renderContextSection({ id: 'writing-call', messages: call.messages });
    const usage = document.createElement('p');
    usage.className = 'context-usage-note';
    const recall = retrievalLabels[call.retrieval] ?? recallStatusLabels[call.recall_status] ?? '';
    usage.textContent = `${counts(call.prompt_tokens)} input tokens · ${counts(call.completion_tokens)} output tokens. ${recall}`;
    const notes = [usage];
    if (call.context_sources) {
      const breakdown = document.createElement('p');
      breakdown.className = 'context-usage-note';
      breakdown.textContent = call.context_sources.length ? call.context_sources.map(({ kind, count, tokens }) =>
        `${contextSourceLabels[kind]} (${counts(count)}, ≈${counts(tokens)} tokens)`
      ).join(' · ') : 'No retrieved excerpts were sent.';
      notes.push(breakdown);
    }
    const { completed_turns, complete_captures } = call.history_coverage;
    if (completed_turns && complete_captures !== null) {
      const coverage = document.createElement('p');
      coverage.className = 'context-usage-note';
      const hasHistory = call.context_sources?.some(({ kind }) => ['recent_scene', 'observations'].includes(kind));
      const prefix = call.context_sources && !hasHistory ? 'Limited verified history for this exchange. ' : '';
      coverage.textContent = `${prefix}Observation captures complete on ${counts(complete_captures)} of ${counts(completed_turns)} prior turns.`;
      notes.push(coverage);
    }
    input.prepend(...notes);
    details.append(summary, input);
    contextSections.append(details);
  }
}

function renderContextSection(section) {
  const content = document.createElement('div');
  content.className = 'context-section-content';

  if (!section.messages) {
    const text = document.createElement('pre');
    text.textContent = section.content;
    content.append(text);
    return content;
  }

  for (const message of section.messages) {
    const turn = document.createElement('article');
    turn.className = 'context-message';
    const role = document.createElement('p');
    role.className = 'context-message-role';
    role.textContent = { user: 'You', assistant: 'Narrator', system: 'System' }[message.role];
    const text = document.createElement('pre');
    text.textContent = message.content;
    turn.append(role, text);
    content.append(turn);
  }
  return content;
}

function loadProfile(worldId) {
  const saved = readSession(worldStorageKey(characterKey, worldId));
  if ([saved?.character, saved?.labels].every((record) =>
    profileFields.every((field) => typeof record?.[field] === 'string' && record[field].trim())
  )) {
    return saved;
  }
  return null;
}

function readSession(key) {
  return readStored('sessionStorage', key);
}

function readLocal(key) {
  return readStored('localStorage', key);
}

function readStored(storage, key) {
  try {
    return JSON.parse(window[storage].getItem(key));
  } catch {
    return null;
  }
}

function saveSession(key, value) {
  return writeStored('sessionStorage', key, value);
}

function savePreference(key, value) {
  return writeStored('localStorage', key, value) || saveSession(key, value);
}

function readNarrationPreferences() {
  return { ...readSession(narrationSettingsKey), ...readLocal(narrationSettingsKey) };
}

function saveNarrationPreference(setting, value) {
  savePreference(narrationSettingsKey, { ...readNarrationPreferences(), [setting]: value });
}

function writeStored(storage, key, value) {
  try {
    window[storage].setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

function appendTurn(action, number) {
  const turn = document.createElement('li');
  turn.className = 'story-turn';
  const divider = document.createElement('p');
  divider.className = 'turn-divider';
  const label = document.createElement('span');
  label.textContent = `Turn ${numberFormat.format(number)}`;
  divider.append(label);
  turn.append(divider);
  appendMessage(turn, action);
  messages.append(turn);
  emptyState.hidden = true;
  return turn;
}

function appendMessage(turn, message, { streaming = false } = {}) {
  const item = document.createElement('div');
  item.classList.add('message', message.role);
  if (streaming) item.setAttribute('aria-busy', 'true');

  const author = document.createElement('p');
  author.className = 'message-author';
  author.textContent = message.role === 'user' ? 'You' : 'Narrator';

  const content = document.createElement('p');
  content.className = 'message-content';
  content.textContent = message.content;

  item.append(author, content);
  turn.append(item);
  return item;
}

function updateTurnActions() {
  const locked = sending || Boolean(activeSchoolSave?.pending || activeSchoolSave?.failure);
  recoverSceneMemoryButton.disabled = locked;
  takeTurn.disabled = locked;
  continueStory.disabled = locked;
  const noTurn = locked || !history.length;
  retryTurn.disabled = noTurn;
  editTurn.disabled = noTurn;
  eraseTurn.disabled = noTurn;
  showCreator.disabled = !selectedWorld || sending || selectedWorld.creator === 'school';
  const canResume = Boolean(selectedWorld && (profile || history.length));
  showStory.disabled = !canResume;
  updatePreviewActions();
  beginAdventure.disabled = locked;
  beginAdventure.hidden = !profile || history.length > 0;
  const saveStatus = activeSchoolSave?.failure?.message
    ?? (activeSchoolSave?.pending ? 'Saving adventure…' : '');
  if (storySaveStatus.textContent !== saveStatus) storySaveStatus.textContent = saveStatus;
  retryStorySave.hidden = !activeSchoolSave?.failure || activeSchoolSave.failure.status === 409;
}

function scrollToLatest(reply) {
  if (reply && reply.offsetHeight > scrollArea.clientHeight) {
    scrollArea.scrollTop += reply.getBoundingClientRect().top - scrollArea.getBoundingClientRect().top;
    return;
  }
  scrollArea.scrollTop = scrollArea.scrollHeight;
}

function isNearLatest() {
  return scrollArea.scrollHeight - scrollArea.scrollTop - scrollArea.clientHeight <= 48;
}

function revealWithin(scroller, element) {
  const frame = scroller.getBoundingClientRect();
  const target = element.getBoundingClientRect();
  const top = target.top < frame.top ? target.top - frame.top : Math.max(0, target.bottom - frame.bottom);
  if (top) scroller.scrollTop += top;
}
