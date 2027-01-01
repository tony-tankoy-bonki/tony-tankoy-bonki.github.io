const grid = document.querySelector('.grid');
const filters = document.querySelector('.filters');
const dialog = document.querySelector('dialog');
const article = dialog.querySelector('article');

function el(tag, className, text) {
  const item = document.createElement(tag);
  item.className = className;
  if (text) item.textContent = text;
  return item;
}

function arrow() {
  const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  icon.setAttribute('class', 'icon');
  icon.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(icon.namespaceURI, 'use');
  use.setAttribute('href', '#out');
  icon.append(use);
  return icon;
}

function art(project) {
  const frame = el('span', 'art');
  const image = el('img', 'visual');
  image.alt = '';
  image.src = project.picture;
  if (project.appIcon) {
    frame.classList.add('app-art');
    const phone = el('span', 'phone');
    phone.append(image);
    const icon = el('img', 'app-icon');
    icon.src = project.appIcon;
    icon.alt = '';
    frame.append(phone, icon);
  } else {
    frame.append(image);
  }
  return frame;
}

function showProject(project) {
  const copy = el('div', 'copy');
  const title = el('h2', '', project.name);
  title.id = 'project-title';
  copy.append(el('div', 'platform', project.platform), title,
    el('p', '', project.description), el('p', '', project.detail));
  if (project.links?.length) {
    const actions = el('div', 'actions');
    project.links.forEach(({label, url}, index) => {
      const link = el('a', index ? 'textlink' : 'pill', label);
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.append(arrow());
      actions.append(link);
    });
    copy.append(actions);
  }
  article.replaceChildren(art(project), copy);
  dialog.showModal();
  dialog.scrollTop = 0;
}

const cards = document.createDocumentFragment();
projects.forEach(project => {
  const card = el('button', 'card');
  card.type = 'button';
  card.dataset.category = project.category;
  card.setAttribute('aria-haspopup', 'dialog');
  const name = el('span', 'name', project.name);
  name.append(arrow());
  card.append(art(project), name, el('span', 'summary', project.summary));
  card.addEventListener('click', () => showProject(project));
  cards.append(card);
});
grid.replaceChildren(cards);

const categories = [...new Set(projects.map(project => project.category))];
if (categories.length > 1) {
  for (const category of ['All', ...categories]) {
    const filter = el('button', '', category);
    filter.type = 'button';
    filter.setAttribute('aria-pressed', category === 'All');
    filter.addEventListener('click', () => {
      for (const other of filters.children) other.setAttribute('aria-pressed', other === filter);
      let count = 0;
      for (const card of grid.children) {
        card.hidden = category !== 'All' && card.dataset.category !== category;
        if (!card.hidden) count++;
      }
      document.querySelector('#results').textContent = count + (count === 1 ? ' project' : ' projects');
    });
    filters.append(filter);
  }
  filters.hidden = false;
}

dialog.querySelector('.close').addEventListener('click', () => dialog.close());
dialog.addEventListener('click', event => {
  if (event.target === dialog) dialog.close();
});
