const contextScopes = [
  {
    id: 'low',
    name: 'Low',
    description: 'The narrator can draw from the students and faculty at your chosen school, along with shared world lore.',
  },
  {
    id: 'high',
    name: 'High',
    description: 'The narrator can draw from the students and faculty at every school in this world, along with shared world lore.',
  },
];

const schoolLevels = [
  { id: 'university', name: 'University' },
  { id: 'high_school', name: 'High school' },
];

const steps = [
  {
    key: 'context_scope', title: 'Choose a context scope', options: contextScopes,
    hint: 'Both scopes use the Hindsight context limit in Narration settings.',
  },
  { key: 'school_id', title: 'Choose a school' },
  { key: 'name', title: 'What is your character’s name?', label: 'Name', limit: 80, placeholder: 'Enter a name' },
  { key: 'alias', title: 'What alias do they go by?', label: 'Alias', limit: 80, placeholder: 'Enter an alias' },
  {
    key: 'role', title: 'What is their role at school?', label: 'School role', limit: 160,
    placeholder: 'For example, student or staff',
  },
  {
    key: 'description', title: 'Describe your character', label: 'Description', limit: 600, rows: 5,
    placeholder: 'What would someone notice about them?',
  },
  {
    key: 'power', title: 'What power do they have?', label: 'Power', limit: 200,
    placeholder: 'Describe a power or enter None',
  },
  {
    key: 'costume', title: 'Describe their costume', label: 'Costume', limit: 300, rows: 4,
    placeholder: 'What do they wear when they take on their alias?',
  },
  {
    key: 'additional_details', title: 'Anything else to know?', label: 'Additional details', limit: 350, rows: 4,
    optional: true,
  },
  { key: 'school_level', title: 'Choose a school level', options: schoolLevels },
];

function normalizeField(value) {
  return value.replace(/\r\n?/gu, '\n').trim().normalize('NFC');
}

export function initSchoolCreator({ title, back, submit, progress, stepLabel, error, onBack, onCreate, onDraftChange }) {
  const panel = document.querySelector('#school-creator');
  const form = panel.closest('form');
  let schools = [];
  let profile;
  let step;
  let session = 0;
  let pending = false;

  function optionsFor(field) {
    return field.key === 'school_id' ? schools : field.options;
  }

  function draftValues(values) {
    const result = {};
    for (const field of steps) {
      const value = values?.[field.key];
      if (typeof value !== 'string') continue;
      const options = optionsFor(field);
      if (options) {
        if (options.some(({ id }) => id === value)) result[field.key] = value;
      } else if (value.length <= field.limit * 2) {
        const text = value.replace(/\r\n?/gu, '\n');
        const controls = field.rows ? text.replace(/\n/gu, '') : text;
        if ([...text].length <= field.limit && !/[\p{Cc}\p{Cs}]/u.test(controls)) result[field.key] = text;
      }
    }
    return result;
  }

  function publishDraft() {
    onDraftChange?.({ kind: 'school', step, values: draftValues(profile) });
  }

  function renderOptions(field, options) {
    const group = document.createElement('div');
    group.className = 'school-creator-options';
    group.setAttribute('role', 'radiogroup');
    group.setAttribute('aria-labelledby', title.id);
    if (field.hint) group.setAttribute('aria-describedby', `school-${field.key}-hint`);

    for (const [index, option] of options.entries()) {
      const label = document.createElement('label');
      label.className = 'school-choice';
      const input = document.createElement('input');
      input.className = 'visually-hidden';
      input.type = 'radio';
      input.name = `school-${field.key}`;
      input.value = option.id;
      input.checked = profile[field.key] === option.id;

      const name = document.createElement('span');
      name.id = `school-${field.key}-option-${index}`;
      name.className = 'school-choice-name';
      name.textContent = option.name;
      input.setAttribute('aria-labelledby', name.id);
      label.append(input, name);

      if (option.description) {
        const description = document.createElement('span');
        description.id = `${name.id}-description`;
        description.className = 'school-choice-description';
        description.textContent = option.description;
        input.setAttribute('aria-describedby', description.id);
        label.append(description);
      }
      group.append(label);
    }
    panel.append(group);
  }

  function renderTextField(field) {
    const label = document.createElement('label');
    const input = document.createElement(field.rows ? 'textarea' : 'input');
    const help = document.createElement('p');

    input.id = `school-${field.key}`;
    input.name = input.id;
    input.className = 'school-creator-input';
    input.autocomplete = 'off';
    input.value = profile[field.key] ?? '';
    input.placeholder = field.placeholder ?? '';
    input.required = !field.optional;
    if (field.rows) input.rows = field.rows;

    label.className = 'visually-hidden';
    label.htmlFor = input.id;
    label.textContent = field.label;
    help.id = `${input.id}-hint`;
    help.className = 'school-creator-hint';
    help.textContent = field.optional ? `Optional. Up to ${field.limit} characters.` : `Up to ${field.limit} characters.`;
    input.setAttribute('aria-describedby', help.id);
    input.setAttribute('aria-errormessage', error.id);
    panel.append(label, input, help);
  }

  function render() {
    const field = steps[step];
    const options = optionsFor(field);
    form.dataset.step = `school-${field.key}`;
    progress.max = steps.length;
    progress.value = step + 1;
    stepLabel.textContent = `Step ${step + 1} of ${steps.length}`;
    title.textContent = field.title;
    submit.textContent = step === steps.length - 1 ? 'Start' : 'Next';
    submit.disabled = false;
    back.disabled = false;
    error.textContent = '';
    panel.replaceChildren();

    if (options) renderOptions(field, options);
    else renderTextField(field);
    if (field.hint) {
      const hint = document.createElement('p');
      hint.id = `school-${field.key}-hint`;
      hint.className = 'school-creator-hint';
      hint.textContent = field.hint;
      panel.append(hint);
    }
    publishDraft();
  }

  function focusHeading() {
    title.focus({ preventScroll: true });
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  }

  function open(catalog, draft) {
    session += 1;
    schools = catalog.schools;
    profile = { school_level: 'university', additional_details: '', ...draftValues(draft?.values) };
    step = 0;
    if (Number.isSafeInteger(draft?.step) && draft.step >= 0 && draft.step < steps.length) {
      step = draft.step;
      const incomplete = steps.slice(0, step).findIndex((field) =>
        !field.optional && !normalizeField(profile[field.key] ?? ''));
      if (incomplete !== -1) step = incomplete;
    }
    pending = false;
    panel.hidden = false;
    panel.inert = false;
    panel.removeAttribute('aria-busy');
    render();
  }

  function close() {
    if (panel.hidden) return;
    session += 1;
    panel.hidden = true;
    panel.inert = false;
    panel.removeAttribute('aria-busy');
    panel.replaceChildren();
    back.disabled = false;
  }

  function goBack() {
    if (panel.hidden || pending) return;
    if (step === 0) {
      onBack();
      return;
    }
    step -= 1;
    render();
    focusHeading();
  }

  function validate(field) {
    const options = optionsFor(field);
    if (options) {
      if (options.some(({ id }) => id === profile[field.key])) return true;
      error.textContent = 'Choose an option to continue.';
      panel.querySelector('input')?.focus();
      return false;
    }

    const input = panel.querySelector('.school-creator-input');
    const value = normalizeField(input.value);
    const controls = field.rows ? value.replace(/\n/gu, '') : value;
    if (!value && !field.optional) error.textContent = `${field.label} is required.`;
    else if ([...value].length > field.limit) error.textContent = `Use ${field.limit} characters or fewer.`;
    else if (/[\p{Cc}\p{Cs}]/u.test(controls)) error.textContent = 'Remove unsupported control characters.';
    if (error.textContent) {
      input.setAttribute('aria-invalid', 'true');
      input.focus();
      return false;
    }
    profile[field.key] = value;
    return true;
  }

  async function next() {
    if (panel.hidden || pending) return;
    const field = steps[step];
    error.textContent = '';
    if (!validate(field)) return;
    if (step < steps.length - 1) {
      step += 1;
      render();
      focusHeading();
      return;
    }

    const revision = session;
    pending = true;
    submit.disabled = true;
    back.disabled = true;
    submit.textContent = 'Saving…';
    panel.setAttribute('aria-busy', 'true');
    panel.inert = true;
    let failed = false;
    try {
      await onCreate({ ...profile });
    } catch (failure) {
      if (revision !== session) return;
      failed = true;
      error.textContent = failure instanceof Error && failure.message
        ? failure.message
        : 'Couldn’t save your character. Try again.';
    } finally {
      if (revision === session) {
        pending = false;
        submit.disabled = false;
        back.disabled = false;
        submit.textContent = failed ? 'Try again' : 'Start';
        panel.removeAttribute('aria-busy');
        panel.inert = false;
        if (failed) submit.focus({ preventScroll: true });
      }
    }
  }

  panel.addEventListener('input', (event) => {
    if (pending || panel.hidden || !profile) return;
    const field = steps[step];
    profile[field.key] = event.target.value;
    event.target.removeAttribute('aria-invalid');
    error.textContent = '';
    publishDraft();
  });

  return { open, close, back: goBack, next };
}
