import { initSchoolCreator } from './school-creator.js';

const fields = [
  ['name', 'Name'],
  ['gender', 'Gender'],
  ['race', 'Race'],
  ['class', 'Class'],
  ['faction', 'Faction'],
  ['location', 'Starting location'],
  ['alignment', 'Alignment'],
];

const optionFields = fields.slice(1);
const stepTitles = {
  name: 'What’s your character’s name?',
  gender: 'Choose your gender',
  race: 'Choose your race',
  class: 'Choose your class',
  faction: 'Choose your faction',
  location: 'Choose your starting location',
  alignment: 'Choose your alignment',
};
const dcQuickstartOptions = {
  gender: 'unspecified',
  race: 'human',
  class: 'detective',
  faction: 'justice_league',
  location: 'gotham_city',
  alignment: 'hero',
};


export function renderPlotEssentials(container, labels = {}) {
  const facts = document.createElement('dl');
  facts.className = 'plot-facts';

  for (const [key, label] of fields) {
    const row = document.createElement('div');
    const term = document.createElement('dt');
    const value = document.createElement('dd');
    term.textContent = label;
    value.textContent = labels[key] || '—';
    if (!labels[key]) value.dataset.empty = '';
    row.append(term, value);
    facts.append(row);
  }

  container.replaceChildren(facts);

  if (labels.name && labels.race && labels.class) {
    const summary = document.createElement('p');
    summary.className = 'plot-intro';
    const gender = labels.gender === 'Unspecified' ? '' : labels.gender;
    const identity = [gender, labels.race, labels.class].filter(Boolean).join(' ');
    summary.textContent = `You are ${labels.name}, ${identity}.`;
    container.prepend(summary);
  }
}

export function initCreator({ onBack, onCreate, onDraftChange }) {
  const entry = document.querySelector('#creator-entry');
  const entryHeading = document.querySelector('#creator-heading');
  const form = document.querySelector('#character-form');
  const stepLabel = document.querySelector('#wizard-step-label');
  const progress = document.querySelector('#wizard-progress');
  const title = document.querySelector('#wizard-title');
  const nameField = document.querySelector('#wizard-name-field');
  const nameInput = document.querySelector('#character-name');
  const genderOptions = document.querySelector('#wizard-gender-options');
  const choices = document.querySelector('#character-options');
  const back = document.querySelector('#wizard-back');
  const submit = document.querySelector('#create-character');
  const error = document.querySelector('#creator-error');
  const dialog = document.querySelector('#option-dialog');
  const dialogTitle = document.querySelector('#option-dialog-title');
  const dialogContent = document.querySelector('#option-dialog-content');
  const dialogClose = document.querySelector('#option-dialog-close');

  let worldId;
  let worldRevision = 0;
  let selected = {};
  let step = 0;
  let catalog;
  let loadPromise;
  let loadFailed = false;
  let detailTrigger;
  let schoolMode = false;
  let schoolOpened = false;
  let schoolDraft;
  let checkDraftAfterOptions = false;
  const schoolCreator = initSchoolCreator({
    title, back, submit, progress, stepLabel, error, onBack,
    onCreate: (character) => onCreate({ character }),
    onDraftChange: (draft) => onDraftChange?.(worldId, draft),
  });

  progress.max = fields.length;

  function setWorld(id, character, creatorType) {
    if (worldId === id) return;
    schoolCreator.close();
    schoolOpened = false;
    schoolDraft = undefined;
    checkDraftAfterOptions = false;
    schoolMode = creatorType === 'school';
    worldId = id;
    ++worldRevision;
    selected = { ...character };
    nameInput.value = selected.name ?? '';
    step = 0;
    catalog = undefined;
    loadPromise = undefined;
    loadFailed = false;
    if (!form.hidden) renderStep();
    if (worldId) loadOptions();
  }

  function focusCurrent() {
    const heading = form.hidden ? entryHeading : title;
    heading.focus({ preventScroll: true });
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  }

  function draftValues(values) {
    const result = {};
    for (const [key, limit] of [['name', 80], ['custom_gender', 50]]) {
      const value = values?.[key];
      if (value === '' || (typeof value === 'string' && value.length <= limit * 2
        && validField(value, limit))) result[key] = value;
    }
    for (const [key] of optionFields) {
      const value = values?.[key];
      if (typeof value === 'string' && value.length <= 128 && validField(value, 128)
        && (!catalog || catalog[key].some(({ id }) => id === value))) result[key] = value;
    }
    return result;
  }

  function checkRestoredStep() {
    const incomplete = fields.slice(0, step).findIndex(([key]) => {
      if (key === 'name') return !validField(cleanField(selected.name), 80);
      if (key === 'gender' && selected.gender === 'custom') {
        return !validField(cleanField(selected.custom_gender), 50);
      }
      return !selected[key];
    });
    if (incomplete !== -1) step = incomplete;
  }

  function publishDraft() {
    if (!schoolMode && !form.hidden && worldId) {
      onDraftChange?.(worldId, { kind: 'classic', step, values: draftValues(selected) });
    }
  }

  function showWizard(visible, { draft } = {}) {
    const hidden = !visible;
    const restoring = visible && draft?.kind === (schoolMode ? 'school' : 'classic');
    if (form.hidden === hidden && !restoring) return;
    form.hidden = hidden;
    entry.hidden = visible;
    if (restoring && schoolMode) {
      if (schoolOpened) schoolCreator.close();
      schoolOpened = false;
      schoolDraft = draft;
    } else if (restoring) {
      selected = draftValues(draft.values);
      nameInput.value = selected.name ?? '';
      step = Number.isSafeInteger(draft.step) && draft.step >= 0 && draft.step < fields.length ? draft.step : 0;
      checkRestoredStep();
      checkDraftAfterOptions = !catalog;
    }
    if (visible) renderStep();
    else if (schoolMode) {
      schoolCreator.close();
      schoolOpened = false;
      schoolDraft = undefined;
    }
  }

  function showDetails(option, trigger) {
    detailTrigger = trigger;
    dialogTitle.textContent = option.name;
    dialogContent.replaceChildren();
    appendDetail(dialogContent, option.details);
    dialog.showModal();
    dialogContent.scrollTop = 0;
    dialogClose.focus();
  }

  function renderStep() {
    if (schoolMode) {
      nameField.hidden = genderOptions.hidden = choices.hidden = true;
      if (catalog) {
        if (!schoolOpened) {
          schoolOpened = true;
          schoolCreator.open(catalog, schoolDraft);
          schoolDraft = undefined;
        }
      } else {
        form.dataset.step = 'school-context_scope';
        progress.max = 10;
        progress.value = 1;
        stepLabel.textContent = 'Step 1 of 10';
        title.textContent = 'Choose a context scope';
        submit.textContent = loadFailed ? 'Try again' : 'Loading…';
        submit.disabled = !loadFailed;
        error.textContent = loadFailed ? 'Couldn’t load the school choices.' : '';
      }
      return;
    }
    progress.max = fields.length;
    const [key] = fields[step];
    form.dataset.step = key;
    stepLabel.textContent = 'Step ' + (step + 1) + ' of ' + fields.length;
    progress.value = step + 1;
    title.textContent = stepTitles[key];
    nameField.hidden = key !== 'name';
    genderOptions.hidden = key !== 'gender';
    choices.hidden = step < 2;
    genderOptions.replaceChildren();
    choices.replaceChildren();

    const needsCatalog = step > 0 && !catalog;
    submit.textContent = needsCatalog && loadFailed ? 'Try again'
      : step === fields.length - 1 ? 'Create character' : 'Next';
    submit.disabled = needsCatalog && !loadFailed;
    error.textContent = needsCatalog && loadFailed ? 'Couldn’t load character options.' : '';

    if (needsCatalog && !loadFailed) {
      const status = document.createElement('p');
      status.setAttribute('role', 'status');
      status.textContent = 'Loading character options…';
      (key === 'gender' ? genderOptions : choices).append(status);
    }
    if (catalog && key === 'gender') renderGenderOptions();
    if (catalog && step >= 2) renderCards(key);
    publishDraft();
  }

  function renderGenderOptions() {
    for (const option of catalog.gender) {
      const label = document.createElement('label');
      label.className = 'gender-choice';

      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'gender';
      radio.className = 'gender-choice-input';
      radio.value = option.id;
      radio.checked = selected.gender === option.id;

      const caption = document.createElement('span');
      caption.className = 'gender-choice-label';
      caption.textContent = option.name;
      label.append(radio, caption, createChoiceStatus());
      genderOptions.append(label);
    }

    const customOption = catalog.gender.some((option) => option.id === 'custom');
    const customField = customOption ? document.createElement('div') : null;
    if (customField) {
      customField.className = 'custom-gender-field';
      customField.hidden = selected.gender !== 'custom';

      const label = document.createElement('label');
      label.htmlFor = 'character-custom-gender';
      label.textContent = 'Your gender';

      const input = document.createElement('input');
      input.type = 'text';
      input.id = 'character-custom-gender';
      input.maxLength = 50;
      input.value = selected.custom_gender ?? '';
      input.addEventListener('input', () => {
        selected.custom_gender = input.value;
        error.textContent = '';
        publishDraft();
      });
      customField.append(label, input);
      genderOptions.append(customField);
    }

    for (const radio of genderOptions.querySelectorAll('input[type="radio"]')) {
      radio.addEventListener('change', () => {
        selected.gender = radio.value;
        error.textContent = '';
        if (customField) customField.hidden = radio.value !== 'custom';
        publishDraft();
      });
    }
  }

  function renderCards(key) {
    for (const entry of catalog[key]) {
      const option = document.createElement('article');
      option.className = 'choice-card';

      const select = document.createElement('button');
      select.type = 'button';
      select.className = 'choice-card-select';
      select.dataset.optionId = entry.id;
      select.setAttribute('aria-label', entry.name);
      select.setAttribute('aria-pressed', String(selected[key] === entry.id));

      const heading = document.createElement('span');
      heading.className = 'choice-card-title';
      heading.textContent = entry.name;
      select.append(heading, createChoiceStatus());

      const excerpt = getExcerpt(entry.details ?? {});
      if (excerpt) {
        const description = document.createElement('span');
        description.className = 'choice-card-excerpt';
        description.textContent = excerpt;
        select.append(description);
      }

      select.addEventListener('click', () => {
        selected[key] = entry.id;
        for (const button of choices.querySelectorAll('.choice-card-select')) {
          button.setAttribute('aria-pressed', String(button === select));
        }
        error.textContent = '';
        publishDraft();
      });

      option.append(select);
      if (entry.details && Object.keys(entry.details).length > 0) {
        const more = document.createElement('button');
        more.type = 'button';
        more.className = 'choice-card-details';
        more.textContent = 'Show more';
        more.setAttribute('aria-label', 'Show more about ' + entry.name);
        more.setAttribute('aria-haspopup', 'dialog');
        more.addEventListener('click', () => showDetails(entry, more));
        option.append(more);
      }
      choices.append(option);
    }
  }

  function complete() {
    const details = { name: cleanField(selected.name) };
    const labels = { name: details.name };
    for (const [key] of optionFields) {
      details[key] = selected[key];
      labels[key] = catalog[key].find((entry) => entry.id === selected[key]).name;
    }
    if (details.gender === 'custom') {
      details.custom_gender = cleanField(selected.custom_gender);
      labels.gender = details.custom_gender;
    }

    step = 0;
    onCreate({ character: details, labels });
  }

  function validateStep(key, label) {
    if (key === 'name') {
      const name = cleanField(nameInput.value);
      if (!validField(name, 80)) {
        error.textContent = 'Enter a character name between 1 and 80 characters.';
        nameInput.focus();
        return false;
      }
      selected.name = name;
      return true;
    }

    if (!catalog[key].some((option) => option.id === selected[key])) {
      error.textContent = 'Choose an option for ' + label.toLowerCase() + '.';
      const container = key === 'gender' ? genderOptions : choices;
      container.querySelector('input, .choice-card-select')?.focus();
      return false;
    }

    if (key === 'gender' && selected.gender === 'custom') {
      const customInput = genderOptions.querySelector('#character-custom-gender');
      const gender = cleanField(customInput.value);
      if (!validField(gender, 50)) {
        error.textContent = 'Enter a custom gender between 1 and 50 characters.';
        customInput.focus();
        return false;
      }
      selected.custom_gender = gender;
    }
    return true;
  }

  function loadOptions() {
    if (loadPromise) return loadPromise;
    if (!worldId) return Promise.resolve(null);
    loadFailed = false;
    const revision = worldRevision;

    loadPromise = fetch(`/api/character-options?${new URLSearchParams({ world_id: worldId })}`)
      .then(async (response) => {
        if (!response.ok) throw new Error('Character options unavailable');
        const result = await response.json();
        if (revision !== worldRevision) return null;
        const validOptions = (options) => Array.isArray(options) && options.length > 0
          && options.every((option) => typeof option?.id === 'string' && typeof option.name === 'string');
        const valid = schoolMode ? result?.creator === 'school' && validOptions(result.schools)
          : optionFields.every(([key]) => validOptions(result?.[key]));
        if (!valid) throw new Error('Invalid character options');
        catalog = result;
        if (checkDraftAfterOptions) {
          checkDraftAfterOptions = false;
          for (const [key] of optionFields) {
            if (!catalog[key].some(({ id }) => id === selected[key])) delete selected[key];
          }
          checkRestoredStep();
        }
        return catalog;
      })
      .catch(() => {
        if (revision === worldRevision) loadFailed = true;
        return null;
      })
      .finally(() => {
        if (revision !== worldRevision) return;
        loadPromise = undefined;
        if (!form.hidden && (schoolMode || step > 0)) renderStep();
      });

    if (!form.hidden && (schoolMode || step > 0)) renderStep();
    return loadPromise;
  }

  async function startQuickstart(signal) {
    if (!worldId) return;
    const revision = worldRevision;
    const options = catalog || await loadOptions();
    if (signal.aborted || revision !== worldRevision) return;

    if (!options) {
      throw new Error('Couldn’t load character options. Try Quickstart again.');
    }

    const preferred = worldId === 'dc_world' ? dcQuickstartOptions : { gender: 'unspecified' };
    const preset = { name: 'Avery Vale' };
    for (const [key] of optionFields) {
      const option = options[key].find((entry) => entry.id === preferred[key])
        ?? options[key].find((entry) => key !== 'gender' || entry.id !== 'custom');
      if (!option) throw new Error('Choose Create a character to start.');
      preset[key] = option.id;
    }

    selected = preset;
    nameInput.value = preset.name;
    complete();
  }

  back.addEventListener('click', () => {
    if (schoolMode) {
      if (schoolOpened) schoolCreator.back();
      else onBack();
      return;
    }
    if (step === 0) {
      onBack();
      return;
    }
    step -= 1;
    renderStep();
    focusCurrent();
  });

  nameInput.addEventListener('input', () => {
    selected.name = nameInput.value;
    error.textContent = '';
    publishDraft();
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (schoolMode) {
      if (schoolOpened) schoolCreator.next();
      else if (loadFailed) loadOptions();
      return;
    }
    if (step > 0 && !catalog) {
      if (loadFailed) loadOptions();
      return;
    }

    const [key, label] = fields[step];
    if (!validateStep(key, label)) return;
    if (step === fields.length - 1) {
      complete();
      return;
    }

    step += 1;
    renderStep();
    focusCurrent();
  });

  dialogClose.addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    if (detailTrigger?.isConnected) detailTrigger.focus();
    detailTrigger = undefined;
  });

  return { focusCurrent, setWorld, showWizard, startQuickstart };
}

function cleanField(value = '') {
  return value.trim().normalize('NFC');
}

function validField(value, maxLength) {
  return value && [...value].length <= maxLength && !/[\p{Cc}\p{Cs}]/u.test(value);
}

function createChoiceStatus() {
  const status = document.createElement('span');
  status.className = 'choice-status';
  status.setAttribute('aria-hidden', 'true');
  return status;
}

function getExcerpt(details = {}) {
  for (const key of ['description', 'overview', 'summary', 'appearance', 'atmosphere', 'purpose']) {
    if (typeof details[key] === 'string' && details[key].trim()) return details[key];
  }
  return Object.values(details).find((entry) => typeof entry === 'string' && entry.trim()) ?? '';
}


function appendDetail(container, value) {
  if (Array.isArray(value)) {
    const list = document.createElement('ul');
    for (const entry of value) {
      const item = document.createElement('li');
      if (entry !== null && typeof entry === 'object') appendDetail(item, entry);
      else item.textContent = String(entry ?? '—');
      list.append(item);
    }
    container.append(list);
    return;
  }

  if (value !== null && typeof value === 'object') {
    const list = document.createElement('dl');
    for (const [key, entry] of Object.entries(value)) {
      const term = document.createElement('dt');
      const definition = document.createElement('dd');
      const title = key.replaceAll('_', ' ');
      term.textContent = title.charAt(0).toUpperCase() + title.slice(1);
      appendDetail(definition, entry);
      list.append(term, definition);
    }
    container.append(list);
    return;
  }

  const text = document.createElement('p');
  text.textContent = String(value ?? '—');
  container.append(text);
}
