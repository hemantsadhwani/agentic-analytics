"""The page around the parts: its HTML frame, its CSS and its one small script."""

from __future__ import annotations

CSS = """
:root{color-scheme:light;--page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;
--grid:#e1e0d9;--axis:#c3c2b7;--ring:rgba(11,11,11,.10);--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--ctx:#c3c2b7;
--good:#006300;--bad:#d03b3b;--critical:#d03b3b;--warning:#fab219;--info:#898781;--wash-critical:#fbeceb;--wash-warning:#fdf5e2}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])){color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;
--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;--axis:#383835;--ring:rgba(255,255,255,.10);--s1:#3987e5;--s2:#d95926;--s3:#199e70;
--ctx:#5f5e59;--good:#0ca30c;--wash-critical:#2e1a1a;--wash-warning:#2e2714}}
:root[data-theme="dark"]{color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;
--axis:#383835;--ring:rgba(255,255,255,.10);--s1:#3987e5;--s2:#d95926;--s3:#199e70;--ctx:#5f5e59;--good:#0ca30c;
--wash-critical:#2e1a1a;--wash-warning:#2e2714}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 16px 48px}
header .eyebrow{color:var(--ink2);font-size:13px;letter-spacing:.02em}
header h1{font-size:30px;line-height:1.2;margin:4px 0 6px;font-weight:650}
header .desc{color:var(--ink2);margin:0 0 12px}
.meta{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px;color:var(--ink2)}
.status{display:inline-block;padding:2px 10px;border-radius:999px;border:1px solid var(--ring);font-weight:600;color:var(--ink)}
.status.ok::before{content:"✓ ";color:var(--good)} .status.warn::before{content:"● ";color:var(--warning)}
.status.bad::before{content:"✕ ";color:var(--bad)}
.banner{background:var(--wash-warning);border-radius:8px;padding:10px 14px;margin:16px 0 0}
mark{background:var(--wash-warning);color:var(--ink);padding:0 3px;border-radius:3px}
.rule{background:var(--wash-warning);border-radius:6px;padding:6px 10px;font-size:14px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:22px 0 12px}
.tile{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:14px 16px}
.tlabel{color:var(--ink2);font-size:13px}
.tvalue{font-size:32px;font-weight:650;line-height:1.15;margin:4px 0 6px}
.deltas{list-style:none;margin:0;padding:0;font-size:13px}
.deltas li{display:flex;gap:6px;align-items:baseline}
.deltas .good span[aria-hidden]{color:var(--good)} .deltas .bad span[aria-hidden]{color:var(--bad)}
.deltas .good{color:var(--ink)} .deltas .bad{color:var(--ink)} .deltas .vs{color:var(--muted)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.summary{font-size:16px;max-width:820px} .summary p{margin:6px 0}
.card{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:18px 20px;margin:16px 0}
.card h2{font-size:18px;margin:0 0 10px;font-weight:650}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(460px,100%),1fr));gap:0 16px;align-items:start}
.decide{border-left:4px solid var(--critical)}
.count{display:inline-block;min-width:22px;text-align:center;font-size:13px;border-radius:999px;background:var(--wash-critical);padding:0 7px;margin-left:4px}
.items{list-style:none;padding:0;margin:0 0 10px}
.item{display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--grid)}
.item:first-child{border-top:0}
.chip{flex:0 0 auto;font-size:12px;font-weight:650;border-radius:6px;padding:2px 8px;min-width:84px}
.chip.critical{background:var(--wash-critical)} .chip.critical span{color:var(--critical)}
.chip.warning{background:var(--wash-warning)} .chip.warning span{color:#b07800}
.chip.info{background:var(--grid)}
.area{font-weight:650} .issue{color:var(--ink)} .figs{color:var(--ink2);font-size:13px;font-variant-numeric:tabular-nums}
.allclear{margin:0} .allclear span{color:var(--good)}
.prose p{margin:8px 0;max-width:780px}
.note{color:var(--muted);font-style:italic}
figure{margin:4px 0 8px}
figcaption{color:var(--muted);font-size:12px}
.legend{list-style:none;display:flex;flex-wrap:wrap;gap:16px;padding:0;margin:0 0 4px;font-size:13px;color:var(--ink2)}
.legend li{display:flex;align-items:center;gap:6px}
.key{display:inline-block}.key.line{width:16px;height:2px;border-radius:1px}.key.rect{width:10px;height:10px;border-radius:2px}
.key.s1{background:var(--s1)}.key.s2{background:var(--s2)}.key.s3{background:var(--s3)}.key.ctx{background:var(--ctx)}
.key.band{width:14px;height:10px;border-radius:2px;background:var(--s1);opacity:.28}
.prov{color:var(--muted);font-size:12px;margin:2px 0 6px}
svg.chart{width:100%;height:auto;display:block;overflow:visible}
svg .grid{stroke:var(--grid);stroke-width:1} svg .axis{stroke:var(--axis);stroke-width:1}
svg text{font:11px system-ui,-apple-system,"Segoe UI",sans-serif;fill:var(--muted);font-variant-numeric:tabular-nums}
svg .cat{fill:var(--ink2);font-size:12px} svg .val,svg .endlab{fill:var(--ink);font-size:12px;font-weight:600}
svg .endname{fill:var(--ink2);font-size:11px}
svg .line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
svg .line.s1{stroke:var(--s1)} svg .line.s2{stroke:var(--s2)} svg .line.s3{stroke:var(--s3)} svg .line.ctx{stroke:var(--ctx)}
svg .dot{stroke:var(--surface);stroke-width:2} svg .dot.s1,svg .bar.s1{fill:var(--s1)} svg .dot.s2,svg .bar.s2{fill:var(--s2)}
svg .dot.s3,svg .bar.s3{fill:var(--s3)} svg .dot.ctx,svg .bar.ctx{fill:var(--ctx)}
svg .hit{fill:transparent;outline:none;cursor:default} svg .hit:focus-visible{stroke:var(--s1);stroke-width:1}
svg .crosshair{stroke:var(--axis);stroke-width:1}
svg .band{fill:var(--s1);fill-opacity:.16;stroke:none}
.tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--ring);
border-radius:8px;padding:8px 10px;font-size:12px;box-shadow:0 4px 16px rgba(0,0,0,.12);z-index:9;max-width:260px}
.tip .tt{color:var(--ink2);margin-bottom:4px} .tip .tr{display:flex;align-items:center;gap:8px}
.tip .tv{font-weight:650;font-variant-numeric:tabular-nums} .tip .tn{color:var(--ink2)}
.tableview{margin-top:6px} .tableview summary{cursor:pointer;color:var(--ink2);font-size:13px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;font-size:13px;margin:8px 0;min-width:50%}
th,td{text-align:left;padding:5px 10px;border-bottom:1px solid var(--grid)} th{color:var(--ink2);font-weight:600}
td.num{text-align:right;font-variant-numeric:tabular-nums}
details.sources{margin-top:24px} details.sources summary{cursor:pointer;font-weight:600}
details.sources h3{font-size:14px;margin:14px 0 2px}
footer{color:var(--muted);font-size:12px;margin-top:20px;border-top:1px solid var(--grid);padding-top:12px}
code{font:12px ui-monospace,Consolas,monospace}
@media print{body{background:#fff}.card,.tile{break-inside:avoid}.tip{display:none}}
"""

JS = """
(function(){var tip=document.createElement('div');tip.className='tip';tip.hidden=true;document.body.appendChild(tip);
function show(el,x,y){var d;try{d=JSON.parse(el.getAttribute('data-tip'))}catch(e){return}
tip.textContent='';var t=document.createElement('div');t.className='tt';t.textContent=d.t;tip.appendChild(t);
d.r.forEach(function(r){var row=document.createElement('div');row.className='tr';var k=document.createElement('span');
k.className='key line '+r[2];var v=document.createElement('span');v.className='tv';v.textContent=r[0];
var n=document.createElement('span');n.className='tn';n.textContent=r[1];row.appendChild(k);row.appendChild(v);
row.appendChild(n);tip.appendChild(row)});tip.hidden=false;
var w=tip.offsetWidth,h=tip.offsetHeight;tip.style.left=Math.min(x+14,window.innerWidth-w-8)+'px';
tip.style.top=Math.max(8,y-h-10)+'px';var svg=el.ownerSVGElement,c=svg&&svg.querySelector('.crosshair');
if(c&&el.hasAttribute('data-x')){c.setAttribute('x1',el.dataset.x);c.setAttribute('x2',el.dataset.x);c.setAttribute('visibility','visible')}}
function hide(el){tip.hidden=true;var svg=el.ownerSVGElement,c=svg&&svg.querySelector('.crosshair');if(c)c.setAttribute('visibility','hidden')}
document.querySelectorAll('[data-tip]').forEach(function(el){
el.addEventListener('pointermove',function(e){show(el,e.clientX,e.clientY)});
el.addEventListener('pointerleave',function(){hide(el)});
el.addEventListener('focus',function(){var b=el.getBoundingClientRect();show(el,b.left+b.width/2,b.top)});
el.addEventListener('blur',function(){hide(el)})})})();
"""

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{css}</style></head>
<body><div class="wrap">
<header><div class="eyebrow">{heading}</div><h1>{period}</h1><p class="desc">{description}</p>
<div class="meta">{status}<span>{checked} numbers checked against the queries</span><span>·</span><span>{unverified} unverified</span>{rules}</div>{warn}</header>
<main>{lead}{decide}<div class="grid2">{cards}</div>
<details class="sources"><summary>Sources: every number in the text, traced to its query cell</summary>
<p>Each number in the text matched (within 0.5%) a cell returned by that section's read-only SQL query or forecast tool. Tiles, charts and tables are drawn by code from the same rows.</p>{sources}</details>
</main>
<footer>{provenance}<br>Generated by sales-control-tower: the model writes the prose; code draws every number.</footer>
</div><script>{js}</script></body></html>
"""
