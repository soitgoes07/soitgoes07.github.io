// Reads Oregon DOT's list of bid tabulations from its own web page. Run it in the browser's console, once on each page:
//   https://www.oregon.gov/odot/Business/Procurement/Pages/Archive.aspx   -> data/raw/oregon/lists/archive-YYYY-MM-DD.txt
//   https://www.oregon.gov/odot/Business/Procurement/Pages/BT.aspx        -> data/raw/oregon/lists/current-YYYY-MM-DD.txt
// Save its result as it is. The page fills its table by script and the site asks robots to stay out of the folder that
// script uses, so pipeline/fetch_oregon.py can't build the list itself. This turns the page's own pages, 100 at a time.
//
// Result: "TOTAL <rows the page says it has> READ <rows read> SHA <SHA-256 of the rows>", then one line per contract:
//   bid opening yymmdd | call number | counties joined by + | contract number | tabulation links, folder shortened
const el = document.querySelectorAll('table')[0];
const d = window.jQuery(el).DataTable();
const once = f => new Promise((ok, no) => {
  window.jQuery(el).one('draw.dt', () => ok());
  f();
  setTimeout(() => no(new Error('timeout')), 25000);
});
if (d.page.len() != 100) await once(() => d.page.len(100).draw());
const pages = d.page.info().pages;
const column = d.columns().header().toArray().findIndex(h => h.innerText.trim() == 'Bid Tabulations');
const seen = new Map();
for (let i = 0; i < pages; i++) {
  if (d.page() != i) {
    await new Promise(r => setTimeout(r, 1500));
    await once(() => d.page(i).draw('page'));
  }
  d.rows().data().toArray().forEach(r => seen.set(JSON.stringify([...r]), 1));
}
const rows = [...seen.keys()].map(x => JSON.parse(x));
const lists = '/odot/Business/Procurement/SiteAssets/Lists/Project/';
const short = h => h.replace(/^https?:\/\/www\.oregon\.gov/i, '')
  .replace(lists + 'EditForm/', 'E>').replace(lists + 'NewForm/', 'N>')
  .replace(lists + 'All%20Items/', 'A>').replace(lists + 'AllItems/', 'B>')
  .replace('/odot/Business/Procurement/DocsConstr/', 'D>');
const text = rows.map(r => {
  const cell = new DOMParser().parseFromString(r[column] || '', 'text/html');
  const links = [...cell.querySelectorAll('a[href]')].map(a => short(a.getAttribute('href')));
  return [r[0].slice(2, 10).replace(/-/g, ''), String(r[1] ?? '').replace(/\.0+$/, ''),
          String(r[2] ?? '').replace(/^;#|;#$/g, '').replace(/;#/g, '+'), r[4], links.join(' ')].join('|');
}).join('\n');
const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
const sha = [...new Uint8Array(digest)].map(x => x.toString(16).padStart(2, '0')).join('');
'TOTAL ' + d.page.info().recordsTotal + ' READ ' + rows.length + ' SHA ' + sha + '\nBEGIN\n' + text + '\nEND'
