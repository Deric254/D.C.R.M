(function () {
  const { html, render, api, when, $ } = App;

  // Who needs you now, and the quickest way to answer each. The message is written for you when it opens.
  App.views.today = {
    title: 'Today',
    async render(el) {
      const d = await api('/today');
      const gp = await api('/grow/due').catch(() => ({ partners: [] }));   // partners whose next step has come due
      const w = await api('/watch/today').catch(() => null);   // the heartbeat: owner only, so a member simply does not see it
      const total = d.replies.length + d.due.length + d.quiet.length;
      const row = (l, why) => {
        const wa = l.is_mobile, mail = l.email && !l.email_bounced;
        return html`<div class="item" style="gap:10px"><div class="grow"><div><a href="#" data-open="${l.id}" style="color:inherit;font-weight:650">${l.name}</a> ${l.grade ? html`<span class="chip ${l.grade}">${App.GRADE_LABEL[l.grade] || l.grade}</span>` : ''}</div>
            <div class="muted small">${l.town || ''}${l.sector ? ' · ' + l.sector : ''} · ${why(l)}</div></div>
          <span class="nowrap">${wa ? html`<button class="btn small primary" data-open="${l.id}" data-ch="whatsapp">WhatsApp</button>` : ''}
            ${mail ? html` <button class="btn small" data-open="${l.id}" data-ch="email">Email</button>` : ''}
            ${!wa && !mail ? html`<button class="btn small" data-open="${l.id}">Open</button>` : ''}</span></div>`;
      };
      const section = (title, hint, rows, why) => html`<section class="panel"><div class="panel-head"><h2>${title}</h2><span class="muted small right">${rows.length}</span></div>
        ${rows.length ? html`<div class="list">${rows.map((l) => row(l, why))}</div>` : html`<div class="empty"><strong>Nothing here</strong>${hint}</div>`}</section>`;

      const watchPanel = (x) => !x ? '' : html`<section class="panel" id="watch-panel"><div class="panel-head"><h2>Needs you first</h2>
          <span class="right"><button class="btn small" data-watch-run>Check now</button></span></div>
        ${x.todo.length ? html`<div>${x.todo.map((a) => html`<div style="padding:10px 16px;border-bottom:1px solid var(--line-2)"><b>${a.what}</b>${a.fix ? html`<div class="muted small" style="margin-top:2px">${a.fix}</div>` : ''}</div>`)}</div>`
          : html`<div class="empty"><strong>${x.action.what}</strong>${x.systems.length ? 'Your linked systems are answering and no campaign has stopped by itself.' : 'Link your other systems on the Settings page and they are watched here.'}</div>`}
        ${x.unsent_alerts ? html`<p class="small" style="color:var(--bad);padding:8px 16px 0"><b>${x.unsent_alerts} alert${x.unsent_alerts === 1 ? '' : 's'} not emailed yet.</b> ${x.last_check && x.last_check.say.includes(': ') ? x.last_check.say.split(': ').slice(1).join(': ') : ''}</p>` : ''}
        ${x.week && x.week.reached ? html`<p class="small" style="padding:8px 16px 0"><b>This week:</b> reached ${x.week.reached}, ${x.week.replied} replied (${x.week.reply_rate}%), ${x.week.meetings} to a meeting, ${x.week.won} won.${x.week.say ? ' ' + x.week.say : ''}</p>` : ''}
        <p class="muted small" style="padding:8px 16px 12px">${x.numbers.new_leads_24h} new lead${x.numbers.new_leads_24h === 1 ? '' : 's'} in 24 hours · ${x.numbers.replies_waiting} repl${x.numbers.replies_waiting === 1 ? 'y' : 'ies'} waiting · ${x.numbers.followups_due} follow-up${x.numbers.followups_due === 1 ? '' : 's'} due · ${x.numbers.systems_total ? `${x.numbers.systems_total - x.numbers.systems_down} of ${x.numbers.systems_total} linked systems answering` : 'no linked systems'}${x.last_check ? ' · last check ' + when(x.last_check.at) : ''}</p></section>`;
      render(el, html`<div class="stack">
        ${watchPanel(w)}
        <p class="muted">${total ? `${total} lead${total === 1 ? '' : 's'} need you. Press a button and the message is already written for that person: answer, follow-up or first hello. Check it, then send.` : (w && w.todo.length ? 'No leads need you right now.' : 'You are all caught up.') + ' Find more leads or start a campaign.'}</p>
        ${section('They replied', 'Replies you have not dealt with appear here, hottest first.', d.replies, (l) => `replied ${when(l.last_reply_at)}`)}
        ${section('Follow-ups due', 'Set a follow-up date on a lead and it shows here on the day.', d.due, (l) => `follow-up date ${l.next_followup}`)}
        ${gp.partners.length ? html`<section class="panel"><div class="panel-head"><h2>Partners to follow up</h2><span class="muted small right">${gp.partners.length}</span></div>
          <div class="list">${gp.partners.map((p) => html`<div class="item" style="gap:10px"><div class="grow"><b>${p.name}</b> <span class="chip">${p.kind}</span>
            <div class="muted small">${p.next_step || 'Follow up'} · due ${p.next_date}</div></div><a class="btn small" href="#/grow">Open</a></div>`)}</div></section>` : ''}
        ${section(`No reply after ${d.wait_days} days`, 'Leads you messaged that stay quiet show up here.', d.quiet,
          (l) => `${l.unanswered} message${l.unanswered === 1 ? '' : 's'} sent, last ${when(l.last_contacted_at)}, no answer`)}
      </div>`);

      $('.stack', el).addEventListener('click', async (e) => {   // on this page's own box, so it never stacks up across visits
        const run = e.target.closest('[data-watch-run]');
        if (run) { run.disabled = true; try { await api('/watch/run', { method: 'POST' }); } catch (err) { App.fail(err); } App.views.today.render(el); return; }
        const b = e.target.closest('[data-open]'); if (!b) return;
        e.preventDefault(); App.openLead(+b.dataset.open, b.dataset.ch);
      });
    },
  };
})();
