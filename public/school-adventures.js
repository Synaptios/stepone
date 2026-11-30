const levels = { university: 'University', high_school: 'High school' };

async function requestWorldData(worldId, path, { method = 'GET', body, signal } = {}) {
  let response;
  try {
    response = await fetch(`/api/worlds/${worldId}${path}`, {
      method, signal,
      ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
  } catch (failure) {
    if (signal?.aborted) throw failure;
    throw new Error('Couldn’t reach the local server. Check that Step One is running and try again.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const failure = new Error(data?.error || 'The school adventure service is unavailable. Try again.');
    failure.status = response.status;
    throw failure;
  }
  return data;
}

export const schoolAdventures = {
  list: (worldId, signal) => requestWorldData(worldId, '/saves', { signal }),
  load: (worldId, id, signal) => requestWorldData(worldId, `/saves/${id}`, { signal }),
  create: (worldId, character) => requestWorldData(worldId, '/saves', { method: 'POST', body: { character } }),
  update: (worldId, id, snapshot) => requestWorldData(worldId, `/saves/${id}`, { method: 'PUT', body: snapshot }),
};

export function renderSchoolSaves(container, saves, onChoose) {
  const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  const items = saves.map((save) => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'world-save-option';
    const name = document.createElement('strong');
    name.textContent = save.character_name;
    const details = document.createElement('span');
    const played = new Date(save.updated_at);
    const time = Number.isNaN(played.getTime()) ? '' : dateFormat.format(played);
    const turns = save.turn_count === 1 ? '1 turn' : `${save.turn_count} turns`;
    details.textContent = [save.school_name, levels[save.school_level], turns, time].filter(Boolean).join(' · ');
    button.append(name, details);
    button.addEventListener('click', () => onChoose(save.id));
    item.append(button);
    return item;
  });
  container.replaceChildren(...items);
  container.hidden = !items.length;
}

export function renderSchoolPlot(container, worldId, { character, schoolName }, onProfile) {
  const intro = document.createElement('p');
  intro.className = 'plot-intro';
  intro.textContent = `You are ${character.name}, also known as ${character.alias}.`;
  const facts = document.createElement('dl');
  facts.className = 'plot-facts school-plot-facts';
  for (const [label, value] of [
    ['School', schoolName], ['Level', levels[character.school_level]], ['Role', character.role],
    ['Description', character.description], ['Power', character.power], ['Costume', character.costume],
    ['Additional details', character.additional_details], ['Context', character.context_scope === 'high' ? 'High' : 'Low'],
  ]) {
    if (!value) continue;
    const row = document.createElement('div');
    const term = document.createElement('dt');
    const detail = document.createElement('dd');
    term.textContent = label;
    detail.textContent = value;
    row.append(term, detail);
    facts.append(row);
  }

  const roster = document.createElement('div');
  roster.className = 'plot-roster';
  const heading = document.createElement('h3');
  heading.textContent = 'School rosters';
  const status = document.createElement('p');
  status.setAttribute('role', 'status');
  roster.append(heading, status);
  container.replaceChildren(intro, facts, roster);

  const params = new URLSearchParams({ school_id: character.school_id, context_scope: character.context_scope });
  async function loadRoster() {
    roster.querySelector('.secondary-button')?.remove();
    status.textContent = 'Loading school rosters…';
    try {
      const { schools } = await requestWorldData(worldId, `/roster?${params}`);
      if (!roster.isConnected) return;
      for (const school of schools) {
        const schoolDetails = rosterGroup(school.name, 'plot-roster-school');
        schoolDetails.open = school.id === character.school_id;
        for (const group of school.groups) {
          const year = rosterGroup(`${group.label} (${group.members.length})`, 'plot-roster-year');
          for (const member of group.members) {
            const person = document.createElement('button');
            person.type = 'button';
            person.className = 'plot-roster-member';
            person.dataset.npcId = member.id;
            person.setAttribute('aria-haspopup', 'dialog');
            const name = document.createElement('span');
            name.textContent = member.name;
            const indicator = document.createElement('span');
            indicator.className = 'plot-roster-thought-indicator';
            indicator.setAttribute('aria-hidden', 'true');
            indicator.hidden = true;
            person.append(name, indicator);
            person.addEventListener('click', () => onProfile(member, school.name, group.label, person));
            year.append(person);
          }
          schoolDetails.append(year);
        }
        roster.append(schoolDetails);
      }
      status.textContent = '';
    } catch {
      if (!roster.isConnected) return;
      status.textContent = 'Couldn’t load the school rosters.';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'secondary-button';
      retry.textContent = 'Retry rosters';
      retry.addEventListener('click', loadRoster);
      roster.append(retry);
    }
  }
  return loadRoster();
}

function rosterGroup(label, className) {
  const details = document.createElement('details');
  details.className = className;
  const summary = document.createElement('summary');
  summary.textContent = label;
  details.append(summary);
  return details;
}
