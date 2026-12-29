(() => {
  const rows = [...document.querySelectorAll('tr.zA')].filter(r => r.offsetParent !== null);
  return rows.map(r => {
    const s = r.querySelector('td.yX span[email]');
    const sub = r.querySelector('span.bqe') || r.querySelector('span.bog');
    const dd = r.querySelector('span.bq3') || r.querySelector('.xW span');
    const unsub = [...r.querySelectorAll('span.aJ6')].some(e => /darse de baja|unsubscribe/i.test(e.textContent));
    const tid = r.querySelector('[data-thread-id]');
    return {
      tid: tid ? tid.getAttribute('data-thread-id') : '',
      from: s ? s.getAttribute('email') : '',
      name: s ? (s.getAttribute('name') || s.textContent) : '',
      subj: sub ? sub.textContent : '',
      date: dd ? (dd.getAttribute('title') || dd.textContent) : '',
      canUnsubscribe: unsub
    };
  });
})()
