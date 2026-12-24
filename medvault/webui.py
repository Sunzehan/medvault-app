"""Single-file local web UI for MedVault (no external assets, works offline)."""

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MedVault — local clinical assistant</title>
<style>
  :root { --navy:#0f2a3f; --teal:#0e7c86; --ink:#1c2733; --muted:#66788a;
          --bg:#f1f5f9; --card:#ffffff; --line:#dbe3ec; --red:#b42318; --redbg:#fee4e2;
          --amber:#8a5a00; --amberbg:#fff4d6; --green:#067647; --greenbg:#dcfae6; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
         background: var(--bg); color: var(--ink); height:100vh; display:flex; flex-direction:column; }
  header { background: var(--navy); color:#fff; padding:10px 20px; display:flex; align-items:center; gap:16px; flex-wrap:wrap; }
  .brand { display:flex; align-items:baseline; gap:12px; }
  header h1 { margin:0; font-size:19px; letter-spacing:.3px; }
  #tagline { font-size:12px; color:#b9d1e0; }
  .tabs { display:flex; gap:4px; margin-left:auto; flex-wrap:wrap; }
  .tab { border:0; background:transparent; color:#cfe2ee; padding:7px 12px; border-radius:8px; cursor:pointer; font-size:13px; }
  .tab:hover { background:rgba(255,255,255,.10); }
  .tab.active { background:#fff; color:var(--navy); font-weight:600; }
  .role-chip { font-size:12px; color:#d8e8f2; border:1px solid rgba(255,255,255,.25); padding:4px 9px; border-radius:999px; white-space:nowrap; }
  .wrap { flex:1; display:flex; min-height:0; }
  aside { width:312px; background:#fff; border-right:1px solid var(--line); padding:14px;
          overflow-y:auto; display:flex; flex-direction:column; gap:11px; }
  .panel { border:1px solid var(--line); border-radius:12px; padding:12px; background:#fbfdff; }
  .panel h3 { margin:0 0 8px; font-size:12px; text-transform:uppercase; letter-spacing:.7px; color:var(--muted); }
  select, textarea, input, button { font: inherit; }
  select, input[type=text], input[type=password], input[type=number] { width:100%; padding:8px 10px; border:1px solid var(--line); border-radius:9px; background:#fff; }
  .status { font-size:12.5px; line-height:1.6; color:var(--muted); }
  .status b { color:var(--ink); font-weight:600; }
  .dot { display:inline-block; width:8px; height:8px; border-radius:50%; background:#12b76a; margin-right:6px; }
  .ex { display:block; width:100%; text-align:left; border:1px solid var(--line); background:#fff;
        border-radius:9px; padding:7px 9px; margin:5px 0; cursor:pointer; font-size:12.8px; }
  .ex:hover { border-color:var(--teal); background:#f0fbfc; }
  .ex small { display:block; color:var(--muted); font-size:11px; margin-bottom:2px; }
  .ex.scn { border-left:3px solid var(--teal); }
  .btn { border:0; border-radius:9px; padding:8px 12px; background:var(--teal); color:#fff; cursor:pointer; }
  .btn.secondary { background:#e7eef5; color:var(--ink); }
  .btn:disabled { opacity:.55; cursor:default; }
  .login-row { display:flex; gap:6px; margin-top:8px; }
  .login-row input { flex:1; min-width:0; }
  .hidden { display:none !important; }
  main { flex:1; display:flex; flex-direction:column; min-width:0; min-height:0; }
  .view { display:none; flex:1; min-height:0; }
  .view.active { display:flex; flex-direction:column; }
  .view-body { flex:1; overflow-y:auto; padding:20px 24px; }
  #msgs { flex:1; overflow-y:auto; padding:20px 26px; display:flex; flex-direction:column; gap:14px; }
  .welcome { max-width:720px; margin:6vh auto 0; text-align:center; color:var(--muted); font-size:14px; line-height:1.7; }
  .welcome b { color:var(--ink); }
  .msg { max-width:900px; }
  .msg.user { align-self:flex-end; background:var(--navy); color:#fff; padding:10px 14px;
              border-radius:14px 14px 4px 14px; max-width:70%; white-space:pre-wrap; font-size:14px; }
  .msg.assistant { align-self:flex-start; width:100%; background:var(--card); border:1px solid var(--line);
                   border-radius:4px 14px 14px 14px; padding:13px 16px; box-shadow:0 1px 2px rgba(15,42,63,.05); }
  .badges { display:flex; gap:6px; flex-wrap:wrap; margin-bottom:8px; }
  .badge { font-size:11px; border-radius:999px; padding:2px 9px; background:#eef4fa; color:#3b536a; }
  .badge.red { background:var(--redbg); color:var(--red); }
  .badge.green { background:var(--greenbg); color:var(--green); }
  .badge.amber { background:var(--amberbg); color:var(--amber); }
  .answer { white-space:pre-wrap; line-height:1.62; font-size:14.2px; }
  .answer.refused { color:var(--red); }
  .cite { font-family: ui-monospace, Menlo, Consolas, monospace; font-size:11.5px; background:#e8f5f6;
          color:#0a6169; border-radius:5px; padding:1px 5px; margin:0 1px; white-space:nowrap; }
  details { margin-top:10px; border-top:1px dashed var(--line); padding-top:8px; font-size:12.5px; color:var(--muted); }
  details summary { cursor:pointer; color:#3b536a; }
  .trace { margin:6px 0 0; padding-left:18px; }
  .trace li { margin:2px 0; }
  table { border-collapse:collapse; margin-top:6px; font-size:11.5px; width:100%; }
  th, td { border:1px solid var(--line); padding:3px 6px; text-align:left; vertical-align:top; }
  th { background:#f4f8fb; color:#48607a; font-weight:600; }
  .composer { border-top:1px solid var(--line); background:#fff; padding:12px 22px; display:flex; gap:10px; }
  textarea { flex:1; resize:none; height:46px; border:1px solid var(--line); border-radius:11px; padding:10px 12px;
             font-size:14px; outline:none; }
  textarea:focus { border-color:var(--teal); }
  .kv { font-family: ui-monospace, Menlo, Consolas, monospace; font-size:11.5px; word-break:break-all; }
  .small { font-size:11.5px; }
  .muted { color:var(--muted); }
  .audit-line { font-size:12.5px; color:var(--green); margin-top:6px; }
  .audit-records { margin-top:8px; display:flex; flex-direction:column; gap:5px; }
  .audit-item { font-size:11.5px; line-height:1.45; border-left:2px solid var(--line); padding-left:6px; color:var(--muted); }
  .audit-item b { color:var(--ink); font-weight:600; }
  .split { flex:1; display:flex; min-height:0; }
  .patient-pane { width:236px; border-right:1px solid var(--line); background:#fff; display:flex; flex-direction:column; min-height:0; }
  .patient-pane .pane-head { padding:12px; border-bottom:1px solid var(--line); display:flex; justify-content:space-between; align-items:center; gap:6px; }
  .patient-pane .pane-head b { font-size:13px; }
  .patient-pane input { margin:10px 12px 6px; width:calc(100% - 24px); }
  .pt-list { flex:1; overflow-y:auto; }
  .pt-item { display:block; width:100%; text-align:left; border:0; border-bottom:1px solid #eef2f6; background:#fff;
             padding:8px 12px; cursor:pointer; font-size:12.8px; color:var(--ink); }
  .pt-item:hover { background:#f3fbfc; }
  .pt-item.active { background:#e8f5f6; color:var(--teal); font-weight:600; border-left:3px solid var(--teal); }
  .chart-pane { flex:1; overflow-y:auto; padding:20px 26px; min-width:0; }
  .empty-chart { color:var(--muted); font-size:13px; padding:18vh 10vw; text-align:center; line-height:1.7; }
  .chart-head { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; margin-bottom:14px; }
  .field-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:10px; }
  .field-card { background:#fff; border:1px solid var(--line); border-radius:11px; padding:10px 12px; }
  .field-card h4 { margin:0 0 6px; font-size:11px; text-transform:uppercase; letter-spacing:.6px; color:var(--muted); }
  .val-row { margin:4px 0; font-size:13px; line-height:1.45; }
  .val { font-weight:600; }
  .chart-section { margin-top:18px; }
  .chart-section h3 { margin:0 0 8px; font-size:12px; text-transform:uppercase; letter-spacing:.7px; color:var(--muted); }
  .timeline-item { display:flex; align-items:center; gap:8px; padding:5px 0; border-bottom:1px dashed #e6edf4; font-size:13px; }
  .tl-dot { width:8px; height:8px; border-radius:50%; background:var(--teal); flex:none; }
  .chunk-card { margin-top:8px; border:1px solid var(--line); border-radius:9px; padding:8px 10px; background:#fff; }
  .chunk-card summary { color:var(--ink); }
  .chunk-text { margin-top:6px; white-space:pre-wrap; font-size:12px; line-height:1.55; color:#334155; }
  .lab-form { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:8px; }
  .lab-form input[type=text] { flex:2; min-width:240px; }
  .lab-form select { width:auto; min-width:120px; }
  .mode-toggles { display:flex; gap:14px; flex-wrap:wrap; margin-top:10px; align-items:center; }
  .mode-toggles label { display:inline-flex; align-items:center; gap:5px; font-size:12.5px; color:var(--ink); }
  .example-chips { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }
  .chip { border:1px solid var(--line); background:#fff; border-radius:999px; padding:4px 10px; cursor:pointer; font-size:11.8px; color:#334155; }
  .chip:hover { border-color:var(--teal); color:var(--teal); }
  .lab-results { display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:14px; margin-top:14px; }
  .lab-col { background:#fff; border:1px solid var(--line); border-radius:12px; padding:12px; min-width:0; }
  .lab-col-head { display:flex; justify-content:space-between; gap:8px; align-items:flex-start; }
  .lab-col .latency { font-size:13px; font-weight:700; color:var(--teal); white-space:nowrap; }
  .table-wrap { overflow-x:auto; }
  .lab-col table { font-size:11px; }
  .lab-col td.excerpt { min-width:160px; color:#475569; }
  .banner { border-radius:10px; padding:10px 12px; font-size:12.8px; line-height:1.55; margin-bottom:12px; }
  .banner.red { background:var(--redbg); color:var(--red); border:1px solid #f5c2bd; }
  .banner.green { background:var(--greenbg); color:var(--green); border:1px solid #a6e3bf; }
  .stats-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(135px,1fr)); gap:10px; margin-bottom:14px; }
  .stat-card { background:#fff; border:1px solid var(--line); border-radius:11px; padding:10px 12px; }
  .stat-card .label { font-size:10.5px; text-transform:uppercase; letter-spacing:.55px; color:var(--muted); }
  .stat-card .value { font-size:19px; font-weight:700; margin-top:3px; }
  .stat-card .value.ok { color:var(--green); }
  .stat-card .value.bad { color:var(--red); }
  .two-col { display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:14px; margin-top:14px; }
  .panel.block { background:#fff; padding:14px; }
  .panel.block h3 { font-size:12px; }
  .audit-head { display:flex; justify-content:space-between; gap:10px; align-items:center; flex-wrap:wrap; }
  .audit-head h3 { margin:0; }
  .audit-filters { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin:10px 0; }
  .audit-filters select, .audit-filters input { width:auto; min-width:120px; padding:6px 8px; font-size:12.5px; }
  .audit-row { border-bottom:1px solid #e8eef4; padding:9px 0; font-size:12.5px; }
  .audit-row:last-child { border-bottom:0; }
  .audit-row .q { margin-top:3px; color:var(--ink); line-height:1.45; word-break:break-word; }
  .audit-row details { margin-top:5px; border-top:1px dashed var(--line); padding-top:5px; }
  .scn-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:8px; }
  .scn-grid .ex { margin:0; height:100%; }
  .modal-bg { position:fixed; inset:0; background:rgba(15,42,63,.45); display:flex; align-items:center; justify-content:center; z-index:20; padding:20px; }
  .modal { background:#fff; border-radius:14px; width:min(760px, 96vw); max-height:92vh; overflow-y:auto; padding:18px 20px; box-shadow:0 18px 50px rgba(15,42,63,.25); }
  .modal h2 { margin:0 0 4px; font-size:18px; }
  .modal p.hint { margin:0 0 12px; color:var(--muted); font-size:12.5px; line-height:1.5; }
  .modal label { display:block; font-size:12px; color:var(--muted); margin:10px 0 4px; text-transform:uppercase; letter-spacing:.5px; }
  .modal textarea { width:100%; height:170px; resize:vertical; font-size:13px; }
  .modal-row { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  .modal-row > div { flex:1; min-width:160px; }
  .modal-actions { display:flex; gap:8px; justify-content:flex-end; margin-top:14px; }
  .ing-result { margin-top:12px; border:1px solid var(--line); border-radius:10px; padding:10px 12px; background:#f8fbfd; font-size:12.5px; }
  .ing-result pre { white-space:pre-wrap; background:#fff; border:1px solid var(--line); border-radius:8px; padding:8px; font-size:11.8px; max-height:160px; overflow:auto; }
  .file-label { display:inline-block; font-size:12px; color:var(--teal); cursor:pointer; text-decoration:underline; }
  .fhir-import { margin-top:14px; border-top:1px dashed var(--line); padding-top:10px; }
  .fhir-import summary { cursor:pointer; font-weight:600; font-size:12.5px; color:var(--teal); }
  .fhir-import textarea { height:120px; font-family:ui-monospace,Menlo,Consolas,monospace; font-size:11.5px; margin-top:8px; }
  .fhir-import .modal-row { margin-top:8px; }
  /* v2.6 live-note lifecycle inventory */
  .note-list { display:flex; flex-direction:column; gap:8px; }
  .note-item { border:1px solid var(--line); border-radius:11px; background:#fff; padding:10px 12px; }
  .note-head { display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; }
  .note-meta { display:flex; gap:6px; flex-wrap:wrap; align-items:center; margin-top:4px; font-size:11.5px; color:var(--muted); }
  .note-preview { margin-top:6px; font-size:12px; line-height:1.55; color:#334155; white-space:pre-wrap; word-break:break-word; }
  /* v2.0 visual polish + Cohort studio + composition gauge */
  header { background:linear-gradient(135deg,#0b2236 0%,#103b52 56%,#0d5b66 100%); box-shadow:0 2px 16px rgba(15,42,63,.20); }
  .panel { box-shadow:0 1px 2px rgba(15,42,63,.03); }
  .btn { transition:background .16s ease, transform .12s ease, box-shadow .16s ease; }
  .btn:hover:not(:disabled) { background:#0b6a73; box-shadow:0 2px 8px rgba(14,124,134,.22); }
  .btn.secondary:hover:not(:disabled) { background:#dde8f1; box-shadow:none; }
  .btn.tiny { padding:4px 8px; font-size:11px; border-radius:7px; }
  .gauge-strip { margin:12px 22px 0; background:#fff; border:1px solid var(--line); border-radius:12px; padding:10px 13px;
                 box-shadow:0 1px 3px rgba(15,42,63,.05); }
  .gauge-head { display:flex; align-items:center; justify-content:space-between; gap:10px; }
  .gauge-title { font-size:10.5px; text-transform:uppercase; letter-spacing:.65px; color:var(--muted); font-weight:600; }
  .gauge-head b { font-size:13px; color:var(--ink); }
  .gauge-track { height:8px; border-radius:999px; background:#edf2f7; overflow:hidden; margin:7px 0 5px; }
  .gauge-fill { height:100%; border-radius:999px; background:var(--teal); transition:width .35s ease, background .35s ease; }
  .gauge-fill.none { background:#98a2b3; }
  .gauge-fill.low { background:#12b76a; }
  .gauge-fill.medium { background:#e08a00; }
  .gauge-fill.high { background:#dc6803; }
  .gauge-fill.critical { background:#d92d20; }
  .gauge-detail { font-size:11.5px; line-height:1.5; color:var(--muted); }
  .cohort-hero { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; flex-wrap:wrap;
                 background:linear-gradient(135deg,#ffffff 0%,#f0fbfc 100%); }
  .cohort-hero h2 { margin:0 0 5px; font-size:20px; color:var(--navy); }
  .cohort-hero p { margin:0; max-width:720px; }
  .cohort-filters { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; align-items:end; }
  .cohort-filters label { display:block; font-size:10.5px; text-transform:uppercase; letter-spacing:.55px;
                          color:var(--muted); margin-bottom:4px; font-weight:600; }
  .cohort-actions-row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:12px; }
  .cohort-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(250px,1fr)); gap:12px; margin-top:12px; }
  .cohort-card { border:1px solid var(--line); border-radius:12px; background:#fff; padding:11px 12px;
                 box-shadow:0 1px 2px rgba(15,42,63,.04); transition:border-color .16s ease, box-shadow .16s ease, transform .16s ease; }
  .cohort-card:hover { border-color:#a7dadd; box-shadow:0 5px 16px rgba(15,42,63,.08); transform:translateY(-1px); }
  .cohort-card-head { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:7px; }
  .cohort-card-head b { font-size:14px; color:var(--navy); }
  .cohort-card .kv-row { display:flex; gap:7px; font-size:11.8px; line-height:1.45; margin:4px 0; }
  .cohort-card .kv-label { color:var(--muted); min-width:62px; text-transform:uppercase; font-size:9.5px;
                           letter-spacing:.4px; padding-top:2px; font-weight:600; }
  .cohort-card .chips { display:flex; flex-wrap:wrap; gap:4px; }
  .mini-chip { font-size:10.5px; background:#eef4fa; color:#3b536a; border-radius:6px; padding:1px 6px; }
  .mini-chip.green { background:var(--greenbg); color:var(--green); }
  .cohort-card .card-actions { display:flex; gap:6px; margin-top:9px; border-top:1px dashed var(--line); padding-top:8px; }
  .ops-panel { display:flex; flex-direction:column; gap:8px; }
  .ops-row { display:grid; grid-template-columns:150px 1fr 110px; gap:8px; align-items:center; font-size:12px; }
  .ops-track { height:8px; background:#edf2f7; border-radius:999px; overflow:hidden; }
  .ops-fill { height:100%; border-radius:999px; background:linear-gradient(90deg,var(--teal),#45c4cb); min-width:3px; }
  .ops-lat { color:var(--muted); font-size:11px; text-align:right; }
  .audit-spark { margin-top:7px; }
  .spark-head { font-size:10px; text-transform:uppercase; letter-spacing:.5px; color:var(--muted); margin-bottom:4px; }
  .spark-svg { width:100%; height:46px; display:block; }
  .spark-legend { display:flex; gap:8px; flex-wrap:wrap; font-size:10px; color:var(--muted); margin-top:3px; }
  .spark-dot { display:inline-block; width:7px; height:7px; border-radius:2px; margin-right:3px; }
  .stat-card { box-shadow:0 1px 2px rgba(15,42,63,.03); }
  .tab { transition:background .15s ease, color .15s ease; }
  /* v2.1 consult bridge, ingest preview, chart insights, cohort analytics */
  .consult-hero { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; flex-wrap:wrap;
                  background:linear-gradient(135deg,#ffffff 0%,#f1f8ff 55%,#eefbf8 100%); }
  .consult-hero h2 { margin:0 0 5px; font-size:20px; color:var(--navy); }
  .consult-hero p { margin:0; max-width:780px; }
  .consult-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(330px,1fr)); gap:14px; margin-top:14px; }
  .consult-grid h3 { font-size:12px; text-transform:uppercase; letter-spacing:.7px; color:var(--muted); margin:0 0 10px; }
  .consult-form { display:grid; grid-template-columns:repeat(auto-fit,minmax(145px,1fr)); gap:10px; align-items:end; }
  .consult-form label { display:block; font-size:10.5px; text-transform:uppercase; letter-spacing:.55px;
                        color:var(--muted); margin-bottom:4px; font-weight:600; }
  .consult-form input[type=text], .consult-form select { width:100%; padding:8px 10px; border:1px solid var(--line); border-radius:9px; background:#fff; }
  .consult-fields { display:flex; gap:7px; flex-wrap:wrap; margin-top:11px; }
  .consult-fields label { display:inline-flex; align-items:center; gap:5px; border:1px solid var(--line);
                          border-radius:999px; padding:5px 10px; font-size:12px; cursor:pointer; background:#fff; }
  .consult-fields label:has(input:checked) { border-color:#8fd4d8; background:#eefafb; color:#0a6169; font-weight:600; }
  .check-row { display:flex; align-items:center; gap:6px; font-size:12px; color:var(--muted); margin-top:9px; }
  .consult-created { margin-top:12px; border:1px solid #a6e3bf; background:linear-gradient(135deg,#f3fff8,#ecfbf8);
                     border-radius:12px; padding:11px 12px; box-shadow:0 2px 10px rgba(14,124,134,.08); }
  .created-head { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:5px; font-size:13px; }
  .consult-code-row { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin:9px 0 6px; }
  .consult-code { font-family:ui-monospace, Menlo, Consolas, monospace; font-size:15px; letter-spacing:.4px;
                  background:#0b2236; color:#d9f6f7; padding:7px 10px; border-radius:8px; word-break:break-all; flex:1; min-width:190px; }
  .consult-list { display:flex; flex-direction:column; gap:7px; margin-top:8px; }
  .consult-item { border:1px solid var(--line); border-radius:10px; padding:8px 10px; background:#fbfdff; font-size:12px; line-height:1.5; }
  .consult-item-head { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }
  .consult-item .actions { margin-top:6px; }
  .consult-bundle { margin-top:12px; border:1px solid #b9dfe3; border-radius:12px; padding:12px; background:#f8fdfd; }
  .bundle-head { display:flex; justify-content:space-between; gap:8px; align-items:center; flex-wrap:wrap; }
  .bundle-purpose { font-size:12px; color:var(--muted); line-height:1.55; margin:6px 0 10px; }
  .bundle-banner { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:12px; }
  .bundle-banner .bundle-title { font-size:16px; font-weight:700; color:var(--navy); }
  .bundle-readonly { font-size:11.5px; color:#0a6169; background:#e8f5f6; border-radius:999px; padding:2px 9px; }
  .bundle-field { background:#fff; border:1px solid var(--line); border-radius:11px; padding:10px 12px; }
  .bundle-field h4 { margin:0 0 6px; font-size:11px; text-transform:uppercase; letter-spacing:.6px; color:var(--muted); }
  .bundle-excerpts { margin-top:12px; }
  .bundle-excerpt { margin-top:7px; border:1px solid var(--line); border-radius:9px; padding:8px 10px; background:#fff; }
  .bundle-excerpt pre { margin:5px 0 0; white-space:pre-wrap; font-size:11.5px; line-height:1.52; color:#334155; font-family:inherit; }
  .preview-head { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }
  .preview-pre { max-height:220px; }
  .redact-tok { background:var(--redbg); color:var(--red); border-radius:4px; padding:0 4px; font-family:ui-monospace, Menlo, Consolas, monospace; font-size:11px; }
  .insight-banner { border-radius:10px; padding:9px 12px; font-size:12.3px; line-height:1.55; margin-bottom:12px; }
  .insight-banner.ok { background:var(--greenbg); color:#05603a; border:1px solid #a6e3bf; }
  .insight-banner.warn { background:var(--amberbg); color:var(--amber); border:1px solid #f2d58a; }
  .field-card.has-variant { border-color:#f2d58a; box-shadow:0 0 0 1px #f7e4ae inset; }
  .field-card h4 .badge { text-transform:none; letter-spacing:0; font-weight:500; margin-left:4px; }
  .lab-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:10px; }
  .lab-card { background:#fff; border:1px solid var(--line); border-radius:11px; padding:10px 12px; }
  .lab-head { display:flex; justify-content:space-between; gap:8px; align-items:baseline; font-size:13px; }
  .lab-value { font-size:21px; font-weight:700; color:var(--navy); margin:4px 0 2px; }
  .lab-value .small { font-size:11.5px; font-weight:500; }
  .lab-delta { font-size:11.5px; font-weight:600; color:var(--teal); background:#e8f5f6; border-radius:999px; padding:2px 7px; margin-left:4px; }
  .lab-spark { width:100%; height:58px; display:block; margin:4px 0 2px; }
  .viz-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(250px,1fr)); gap:12px; }
  .viz-card { background:#fff; border:1px solid var(--line); border-radius:12px; padding:11px 12px; box-shadow:0 1px 2px rgba(15,42,63,.03); }
  .viz-card h4 { margin:0 0 9px; font-size:11px; text-transform:uppercase; letter-spacing:.65px; color:var(--muted); }
  .viz-bar-row { display:grid; grid-template-columns:112px 1fr 34px; gap:7px; align-items:center; width:100%;
                 border:0; background:transparent; padding:3px 0; cursor:pointer; text-align:left; font-size:11.5px; color:var(--ink); }
  .viz-bar-row:hover .viz-bar-label { color:var(--teal); text-decoration:underline; }
  .viz-bar-label { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .viz-bar-track { height:8px; background:#edf2f7; border-radius:999px; overflow:hidden; }
  .viz-bar-fill { height:100%; border-radius:999px; background:linear-gradient(90deg,#0e7c86,#45c4cb); min-width:3px; }
  .viz-bar-num { text-align:right; color:var(--muted); font-variant-numeric:tabular-nums; }
  .viz-side-track { display:flex; height:15px; border-radius:999px; overflow:hidden; background:#edf2f7; margin:6px 0 8px; }
  .viz-side-seg { min-width:2px; }
  .viz-legend { display:flex; flex-wrap:wrap; gap:6px 10px; font-size:11px; color:var(--muted); }
  .viz-legend b { color:var(--ink); }
  .viz-cols { display:flex; align-items:flex-end; gap:6px; height:92px; padding-top:4px; }
  .viz-col { flex:1; min-width:0; display:flex; flex-direction:column; align-items:center; justify-content:flex-end; gap:3px; height:100%; }
  .viz-col-bar { width:100%; max-width:28px; border-radius:5px 5px 2px 2px; background:linear-gradient(180deg,#45c4cb,#0e7c86); min-height:3px; }
  .viz-col-label { font-size:9.5px; color:var(--muted); white-space:nowrap; transform:rotate(-25deg); transform-origin:center; }
  .viz-summary { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }
  .viz-pill { font-size:11px; background:#eef4fa; color:#3b536a; border-radius:7px; padding:2px 7px; }
  /* v2.2 care timeline, chart export, access & privacy monitor */
  .tl-toolbar { display:flex; justify-content:space-between; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }
  .tl-chips { display:flex; gap:6px; flex-wrap:wrap; }
  .tl-chip { border:1px solid var(--line); background:#fff; border-radius:999px; padding:4px 11px; font-size:11.5px;
             color:#3b536a; cursor:pointer; transition:all .15s ease; }
  .tl-chip:hover { border-color:#8fd4d8; color:var(--teal); }
  .tl-chip.active { background:#0e7c86; border-color:#0e7c86; color:#fff; font-weight:600; box-shadow:0 2px 8px rgba(14,124,134,.22); }
  .ct-list { position:relative; display:flex; flex-direction:column; gap:8px; }
  .ct-list:before { content:""; position:absolute; left:97px; top:8px; bottom:8px; width:2px;
                    background:linear-gradient(180deg,#cfe9ec,#e6eef5); border-radius:2px; }
  .ct-item { display:grid; grid-template-columns:80px 24px 1fr; gap:0 6px; align-items:stretch; }
  .ct-item.hidden { display:none; }
  .ct-date { text-align:right; padding-top:9px; font-size:11.5px; font-variant-numeric:tabular-nums; color:#536579; line-height:1.25; }
  .ct-date .anchor { display:block; font-size:9.5px; color:var(--muted); margin-top:1px; }
  .ct-rail { position:relative; display:flex; justify-content:center; }
  .ct-dot { width:10px; height:10px; border-radius:50%; margin-top:11px; border:2px solid #fff;
            box-shadow:0 0 0 2px #cfe9ec; background:#0e7c86; z-index:1; flex:none; }
  .ct-item[data-type="visit"] .ct-dot { background:#0b2236; box-shadow:0 0 0 2px #c8d6e5; }
  .ct-item[data-type="lab"] .ct-dot { background:#2e90fa; box-shadow:0 0 0 2px #cfe2ff; }
  .ct-item[data-type="medication"] .ct-dot { background:#0e9f6e; box-shadow:0 0 0 2px #c8f1df; }
  .ct-item[data-type="finding"] .ct-dot { background:#7c3aed; box-shadow:0 0 0 2px #e2d6fb; }
  .ct-card { background:#fff; border:1px solid var(--line); border-radius:10px; padding:8px 11px; margin-bottom:2px;
             box-shadow:0 1px 2px rgba(15,42,63,.03); transition:border-color .15s ease, box-shadow .15s ease, transform .15s ease; }
  .ct-card:hover { border-color:#a7dadd; box-shadow:0 4px 12px rgba(15,42,63,.07); transform:translateY(-1px); }
  .ct-head { display:flex; align-items:center; gap:6px; flex-wrap:wrap; font-size:12.8px; }
  .ct-head b { color:var(--ink); }
  .ct-detail { font-size:11.8px; color:#536579; margin-top:2px; line-height:1.45; }
  .ct-badge { font-size:9.5px; font-weight:700; text-transform:uppercase; letter-spacing:.45px; border-radius:5px; padding:1px 6px; }
  .ct-badge.visit { background:#e8eef5; color:#0b2236; }
  .ct-badge.lab { background:#e6f0ff; color:#175cd3; }
  .ct-badge.medication { background:var(--greenbg); color:#05603a; }
  .ct-badge.finding { background:#f1eafd; color:#5925dc; }
  .ct-delta { font-size:10.5px; font-weight:600; border-radius:999px; padding:1px 6px; background:#eef4fa; color:#3b536a; }
  .ct-delta.up { background:#fff1f0; color:#b42318; }
  .ct-delta.down { background:#ecfdf3; color:#067647; }
  .monitor-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(128px,1fr)); gap:10px; margin-bottom:12px; }
  .monitor-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(255px,1fr)); gap:12px; }
  .monitor-card { background:#fff; border:1px solid var(--line); border-radius:12px; padding:11px 12px;
                  box-shadow:0 1px 2px rgba(15,42,63,.03); }
  .monitor-card h4 { margin:0 0 9px; font-size:11px; text-transform:uppercase; letter-spacing:.65px; color:var(--muted); }
  .mon-role-row { display:grid; grid-template-columns:86px 1fr 66px; gap:8px; align-items:center; margin:6px 0; font-size:11.5px; }
  .mon-role-row > span:first-child { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .mon-track { height:9px; background:#edf2f7; border-radius:999px; overflow:hidden; display:flex; }
  .mon-allow { background:linear-gradient(90deg,#0e7c86,#45c4cb); height:100%; }
  .mon-deny { background:#d92d20; height:100%; margin-left:1px; min-width:2px; }
  .mon-count { text-align:right; color:var(--muted); font-variant-numeric:tabular-nums; }
  .mon-flags { display:flex; flex-direction:column; gap:7px; }
  .mon-flag { border-radius:9px; padding:8px 10px; font-size:11.8px; line-height:1.45; border:1px solid var(--line); background:#f8fbfd; }
  .mon-flag.warn { background:var(--amberbg); border-color:#f2d58a; color:#7a4b00; }
  .mon-flag.info { background:#f0f8ff; border-color:#cde5fa; color:#1d4e89; }
  .mon-flag b { display:block; font-size:12px; margin-bottom:1px; }
  .mon-denied { margin-top:12px; border-top:1px dashed var(--line); padding-top:10px; }
  .mon-denied-row { display:grid; grid-template-columns:156px 78px 124px 1fr; gap:8px; padding:5px 0;
                    border-bottom:1px dashed #e6edf4; font-size:11.5px; align-items:center; }
  .mon-denied-row:last-child { border-bottom:0; }
  .mon-reason { color:var(--red); font-weight:600; }
  .monitor-actions { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .monitor-empty { color:var(--muted); font-size:12px; padding:10px 0; }
  .operator-banner { background:var(--greenbg); color:#05603a; border:1px solid #a6e3bf; border-radius:10px;
                     padding:9px 12px; font-size:12.3px; line-height:1.5; margin-bottom:12px; }
  .operator-mode .tab:not([data-view="privacy"]),
  .operator-mode .care-only { display:none !important; }
  .consent-form { display:grid; grid-template-columns:130px 1fr 165px auto auto; gap:8px; align-items:center; margin-top:10px; }
  .consent-form input, .consent-form select, .ledger-input { padding:8px 9px; border:1px solid var(--line); border-radius:8px;
                                       font:inherit; font-size:12px; background:#fff; color:var(--ink); }
  .ledger-toolbar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .ledger-toolbar input { width:120px; }
  .held-note { color:#8a5a00; padding:5px 10px 0; }
  .consent-reason { color:var(--muted); font-size:11.5px; }
  .ledger-hold { background:var(--amber-bg,#fff7e6); border:1px solid #f3d19e; border-radius:10px;
                 padding:9px 12px; font-size:12px; margin:10px 0; line-height:1.5; }
  .ledger-event { border-bottom:1px dashed #e6edf4; padding:7px 0; font-size:12px; }
  .ledger-event:last-child { border-bottom:0; }
  @media (max-width:720px) {
    .ct-item { grid-template-columns:66px 18px 1fr; }
    .ct-list:before { left:80px; }
    .mon-denied-row { grid-template-columns:1fr 1fr; }
    .consent-form { grid-template-columns:1fr 1fr; }
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>MedVault</h1>
    <span id="tagline">privacy-first local clinical assistant · role-scoped ChromaDB RAG · nothing leaves this machine</span>
  </div>
  <nav class="tabs" id="tabs">
    <button class="tab active" data-view="chat">Chat</button>
    <button class="tab" data-view="patients">Patient workbench</button>
    <button class="tab" data-view="cohort">Cohort studio</button>
    <button class="tab" data-view="consults">Consult bridge</button>
    <button class="tab" data-view="retrieval">Retrieval lab</button>
    <button class="tab" data-view="privacy">Privacy &amp; audit</button>
  </nav>
  <span class="role-chip" id="roleChip">no role</span>
</header>
<div class="wrap">
  <aside>
    <div class="panel care-only">
      <h3>Care team role</h3>
      <select id="role"></select>
      <div id="loginBox" class="hidden">
        <div class="status" style="margin-top:8px">Care-team keys are bound to one role; operator keys unlock global audit views.</div>
        <div class="login-row">
          <input type="password" id="accessKey" placeholder="Access key">
          <button class="btn" id="loginBtn">Sign in</button>
        </div>
        <div id="loginMsg" class="status" style="margin-top:6px"></div>
      </div>
      <button class="btn secondary hidden" id="logoutBtn" style="margin-top:8px;width:100%">Sign out / switch key</button>
      <div class="status" id="roleinfo" style="margin-top:8px"></div>
    </div>
    <div class="panel care-only">
      <h3>Demo scenarios</h3>
      <button class="ex scn" data-scn="inscope"><small>1 · Role-scoped Q&amp;A</small>Ask about an authorized patient</button>
      <button class="ex scn" data-scn="refusal"><small>2 · Out-of-scope refusal</small>Ask about another team's patient</button>
      <button class="ex scn" data-scn="live"><small>3 · Live note → query</small>Add a de-identified note, then ask</button>
      <button class="ex scn" data-scn="lab"><small>4 · Retrieval comparison</small>Same question, three retrieval modes</button>
      <button class="ex scn" data-scn="cohort"><small>5 · Cohort studio</small>Filter the authorized cohort and export</button>
      <button class="ex scn" data-scn="consult"><small>6 · Consult bridge</small>Share the minimum necessary across teams</button>
      <button class="ex scn" data-scn="timeline"><small>7 · Care timeline</small>Citation-backed patient timeline + chart export</button>
    </div>
    <div class="panel care-only">
      <h3>Live records</h3>
      <button class="btn" id="openIngest" style="width:100%">+ Add clinical note</button>
      <div class="status" style="margin-top:7px">New records are de-identified, scanned and indexed locally.</div>
    </div>
    <div class="panel">
      <h3>Local service</h3>
      <div class="status" id="health"><span class="dot"></span>checking…</div>
    </div>
    <div class="panel">
      <h3>Privacy snapshot</h3>
      <div class="status" id="privstatus">loading…</div>
    </div>
    <div class="panel">
      <h3>Recent activity</h3>
      <div id="auditSpark" class="audit-spark"></div>
      <div id="auditRecent" class="audit-records"><div class="status">loading…</div></div>
    </div>
    <div class="panel care-only">
      <h3>Try a question</h3>
      <div id="examples"></div>
    </div>
  </aside>
  <main>
    <section class="view active" id="view-chat">
      <div id="privacyGauge" class="gauge-strip hidden">
        <div class="gauge-head">
          <span class="gauge-title">Session re-identification surface · authorized scope only</span>
          <b id="gaugeValue">—</b>
        </div>
        <div class="gauge-track"><div id="gaugeFill" class="gauge-fill none" style="width:0%"></div></div>
        <div id="gaugeDetail" class="gauge-detail"></div>
      </div>
      <div id="msgs">
        <div class="welcome" id="welcome">
          <b>Ask a question about a patient in your care team's scope.</b><br>
          Try the examples on the left, add a fresh clinical note, then ask a follow-up question in the same thread.
          Questions about patients outside your role are refused before retrieval; every request is written to the local audit log.
        </div>
      </div>
      <div class="composer">
        <textarea id="q" placeholder="e.g. What diagnosis and visit date are recorded for patient p0022?"></textarea>
        <button class="btn secondary" id="newThread" title="Start a new session and clear the chat">New thread</button>
        <button class="btn" id="send">Ask</button>
      </div>
    </section>

    <section class="view" id="view-patients">
      <div class="split">
        <div class="patient-pane">
          <div class="pane-head"><b>Authorized patients</b><span class="badge" id="ptCount">0</span></div>
          <div id="ptHeldNotice" class="status held-note"></div>
          <input type="text" id="ptSearch" placeholder="Filter patient id…">
          <div id="ptList" class="pt-list"></div>
        </div>
        <div class="chart-pane" id="ptChart">
          <div class="empty-chart"><b>Patient workbench</b><br>Only patients in the active role's scope are listed.<br>Select a patient to view their structured chart with source citations.</div>
        </div>
      </div>
    </section>

    <section class="view" id="view-cohort">
      <div class="view-body">
        <div class="panel block cohort-hero">
          <div>
            <h2>Cohort studio</h2>
            <p class="status">Build a structured cohort from the active role's authorized, de-identified records.
              Every filter runs over the scoped catalog only; results carry field-level citations and can be exported as CSV.
              Every search is written to the hash-chained audit log.</p>
          </div>
          <button class="btn secondary" id="cohortRefresh">Refresh scope</button>
        </div>
        <div class="panel block" style="margin-top:14px">
          <h3>Structured filters</h3>
          <div class="cohort-filters">
            <div><label for="cohortDiagnosis">Diagnosis</label><select id="cohortDiagnosis"><option value="">Any diagnosis</option></select></div>
            <div><label for="cohortDrug">Medication</label><select id="cohortDrug"><option value="">Any medication</option></select></div>
            <div><label for="cohortSide">Lesion side</label><select id="cohortSide">
              <option value="">Any side</option><option value="left">left</option>
              <option value="right">right</option><option value="bilateral">bilateral</option></select></div>
            <div><label for="cohortMin">Min size (cm)</label><input type="number" id="cohortMin" min="0" step="0.1" placeholder="0.0"></div>
            <div><label for="cohortMax">Max size (cm)</label><input type="number" id="cohortMax" min="0" step="0.1" placeholder="10.0"></div>
            <div><label for="cohortFrom">Visit from</label><input type="date" id="cohortFrom"></div>
            <div><label for="cohortTo">Visit to</label><input type="date" id="cohortTo"></div>
          </div>
          <div class="cohort-actions-row">
            <button class="btn" id="cohortRun">Find patients</button>
            <button class="btn secondary" id="cohortClear">Clear filters</button>
            <button class="btn secondary" id="cohortCsv">Export CSV</button>
            <button class="btn secondary" id="cohortCopy">Copy patient IDs</button>
            <span id="cohortMsg" class="status"></span>
          </div>
        </div>
        <div class="stats-grid" id="cohortStats" style="margin-top:14px"></div>
        <div id="cohortAnalytics" class="viz-grid hidden" style="margin-top:14px"></div>
        <div class="panel block" style="margin-top:14px">
          <div class="audit-head"><h3>Authorized patients matching filters</h3><span id="cohortCount" class="badge">0</span></div>
          <div id="cohortResults"><div class="empty-chart" style="padding:7vh 6vw;padding-left:0;padding-right:0">Loading the authorized cohort…</div></div>
        </div>
      </div>
    </section>

    <section class="view" id="view-consults">
      <div class="view-body">
        <div class="panel block consult-hero">
          <div>
            <h2>Consult bridge</h2>
            <p class="status">A privacy-preserving referral across care teams: the issuing team chooses one patient, only the fields needed, and a short expiry. No chart copy is stored with the grant; the receiving team opens a read-only minimum-necessary bundle rebuilt from the issuing team's current scoped records. Create, open and revoke are hash-chain audited.</p>
          </div>
          <span class="badge green">time-limited · revocable · audited</span>
        </div>
        <div class="consult-grid">
          <div class="panel block">
            <h3>1 · Create a scoped referral</h3>
            <div class="consult-form">
              <div><label for="consultPatient">Patient in your scope</label><select id="consultPatient"></select></div>
              <div><label for="consultToRole">Target care team</label><select id="consultToRole"></select></div>
              <div><label for="consultTtl">Expires in</label><select id="consultTtl">
                <option value="15">15 minutes</option>
                <option value="30" selected>30 minutes</option>
                <option value="60">1 hour</option>
                <option value="240">4 hours</option>
              </select></div>
              <div><label for="consultPurpose">Purpose (required)</label><input type="text" id="consultPurpose" maxlength="240" placeholder="e.g. oncology review"></div>
            </div>
            <div class="consult-fields" id="consultFields">
              <label><input type="checkbox" value="diagnosis" checked> Diagnosis</label>
              <label><input type="checkbox" value="drug" checked> Medications</label>
              <label><input type="checkbox" value="lab" checked> Labs</label>
              <label><input type="checkbox" value="size"> Lesion size</label>
              <label><input type="checkbox" value="side"> Lesion side</label>
              <label><input type="checkbox" value="visit"> Visit dates</label>
            </div>
            <label class="check-row"><input type="checkbox" id="consultExcerpts"> Include supporting de-identified excerpts (off = structured fields + citations only)</label>
            <div class="cohort-actions-row">
              <button class="btn" id="consultCreate">Create referral code</button>
              <button class="btn secondary" id="consultRefresh">Refresh</button>
              <span id="consultMsg" class="status"></span>
            </div>
            <div id="consultCreated" class="consult-created hidden"></div>
          </div>
          <div class="panel block">
            <h3>2 · Open a referral code</h3>
            <p class="status" style="margin:0 0 8px">Enter the code you received. Only the addressed role can open it, and only until it expires or the issuing team revokes it.</p>
            <div class="consult-form">
              <div><label for="consultCode">Referral code</label><input type="text" id="consultCode" autocomplete="off" placeholder="Paste the code from the issuing team"></div>
              <div style="display:flex;align-items:end"><button class="btn" id="consultRedeem">Open referral</button></div>
            </div>
            <div id="consultRedeemMsg" class="status" style="margin-top:8px"></div>
            <div id="consultBundle" class="consult-bundle hidden"></div>
          </div>
        </div>
        <div class="two-col">
          <div class="panel block">
            <div class="audit-head"><h3>Issued by this role</h3><span id="consultIssuedCount" class="badge">0</span></div>
            <div id="consultIssued" class="consult-list"><div class="status">loading…</div></div>
          </div>
          <div class="panel block">
            <div class="audit-head"><h3>Opened by this role</h3><span id="consultReceivedCount" class="badge">0</span></div>
            <div id="consultReceived" class="consult-list"><div class="status">loading…</div></div>
          </div>
        </div>
      </div>
    </section>

    <section class="view" id="view-retrieval">
      <div class="view-body">
        <div class="panel block">
          <h3>Retrieval lab</h3>
          <p class="status" style="margin:0">Run the same question through several retrieval configurations against the role's authorized ChromaDB pool.
            Every call uses the same <span class="kv">patient_id ∈ scope</span> pre-filter as the product; no out-of-scope vector is scored.</p>
          <div class="lab-form">
            <input type="text" id="labQ" placeholder="e.g. What diagnosis and treatment plan are recorded for patient p0022?">
            <select id="labPatient"></select>
            <select id="labK">
              <option value="3">k = 3</option>
              <option value="5" selected>k = 5</option>
              <option value="8">k = 8</option>
              <option value="10">k = 10</option>
            </select>
            <button class="btn" id="labRun">Run comparison</button>
          </div>
          <div class="mode-toggles" id="labModes"></div>
          <div class="example-chips" id="labExamples"></div>
        </div>
        <div id="labOut" style="margin-top:14px">
          <div class="empty-chart" style="padding:12vh 10vw">Choose a question (or use a scenario button) and run a comparison to see live top chunks, scores, latency and scope filtering.</div>
        </div>
      </div>
    </section>

    <section class="view" id="view-privacy">
      <div class="view-body">
        <div id="operatorBanner" class="operator-banner hidden">Operator session · global audit and privacy views across all care teams. Team-scoped actions require a care-team access key.</div>
        <div class="panel block" id="consentPanel" style="margin-bottom:14px">
          <div class="audit-head">
            <div>
              <h3>Consent &amp; AI-processing holds</h3>
              <span class="status">Operator control: place a patient-level hold to exclude them from chat, RAG, search, chart, FHIR export, cohort, consult and live ingest paths immediately.</span>
            </div>
            <span id="consentMsg" class="status"></span>
          </div>
          <div class="consent-form">
            <input type="text" id="consentPatient" placeholder="Patient id (e.g. p0022)" autocomplete="off">
            <input type="text" id="consentReason" placeholder="Reason (required, e.g. patient objection)" maxlength="240">
            <select id="consentTtl" title="Optional auto-expiry window for this hold">
              <option value="">No auto-expiry</option>
              <option value="15">Auto-expire: 15 minutes</option>
              <option value="60">Auto-expire: 1 hour</option>
              <option value="480">Auto-expire: 8 hours</option>
              <option value="1440">Auto-expire: 24 hours</option>
              <option value="10080">Auto-expire: 7 days</option>
            </select>
            <button class="btn" id="consentHold">Place AI hold</button>
            <button class="btn secondary" id="consentRefresh">Refresh</button>
          </div>
          <div id="consentList" class="consult-list" style="margin-top:10px"><div class="status">loading…</div></div>
        </div>
        <div class="panel block" id="ledgerPanel" style="margin-bottom:14px">
          <div class="audit-head">
            <div>
              <h3>Patient access ledger</h3>
              <span class="status">Accounting of access across all teams: queries, searches, exports, consults, consent holds and refused attempts touching one patient.</span>
            </div>
            <div class="ledger-toolbar">
              <input type="text" id="ledgerPatient" class="ledger-input" placeholder="Patient id" autocomplete="off">
              <button class="btn secondary" id="ledgerLoad">Open ledger</button>
              <span id="ledgerMsg" class="status"></span>
            </div>
          </div>
          <div id="ledgerOut" class="status" style="margin-top:10px">Enter a patient id to build the access ledger.</div>
        </div>
        <div class="stats-grid" id="privCards"></div>
        <div class="panel block" id="auditMonitorPanel" style="margin-bottom:14px">
          <div class="audit-head">
            <div>
              <h3>Access &amp; privacy monitor</h3>
              <span class="status">live aggregates from the hash-chained audit log · metadata only, no question text</span>
            </div>
            <div class="monitor-actions">
              <span id="auditMonitorMsg" class="status"></span>
              <button class="btn secondary" id="auditReport">Download audit report</button>
            </div>
          </div>
          <div id="auditMonitor" style="margin-top:10px"><div class="status">loading…</div></div>
        </div>
        <div class="two-col">
          <div class="panel block">
            <h3>Access control &amp; roles</h3>
            <div id="accessControl" class="status">loading…</div>
          </div>
          <div class="panel block">
            <h3>Privacy layers active</h3>
            <div class="status">
              1. role scope checked before retrieval (out-of-scope references refused)<br>
              2. ChromaDB <span class="kv">where patient_id ∈ scope</span> pre-filter on every query<br>
              3. records de-identified at ingest + before the model sees text<br>
              4. output identifier screen + citation grounding check<br>
              5. hash-chained audit record for every query, ingest and retrieval comparison<br>
              6. dry-run de-identification preview + time-limited, revocable consult micro-grants<br>
              7. citation-backed care timeline, conflict-aware chart review and a live access/refusal monitor<br>
              8. operator consent holds exclude held patients from every AI path; de-identified FHIR R4 export and patient access ledger
            </div>
          </div>
        </div>
        <div class="panel block" style="margin-top:14px">
          <h3>Demo scenarios</h3>
          <div class="scn-grid">
            <button class="ex scn" data-scn="inscope"><small>1 · Role-scoped Q&amp;A</small>Ask about an authorized patient</button>
            <button class="ex scn" data-scn="refusal"><small>2 · Out-of-scope refusal</small>Ask about another team's patient</button>
            <button class="ex scn" data-scn="live"><small>3 · Live note → query</small>Add a de-identified note, then ask</button>
            <button class="ex scn" data-scn="lab"><small>4 · Retrieval comparison</small>Same question, three retrieval modes</button>
            <button class="ex scn" data-scn="cohort"><small>5 · Cohort studio</small>Structured filter, citations, CSV export</button>
            <button class="ex scn" data-scn="consult"><small>6 · Consult bridge</small>Minimum-necessary referral across teams</button>
            <button class="ex scn" data-scn="timeline"><small>7 · Care timeline &amp; monitor</small>Unified patient timeline, chart export, audit insights</button>
          </div>
        </div>
        <div class="panel block" style="margin-top:14px">
          <h3>Request operations · live</h3>
          <div id="opsPanel" class="ops-panel"><div class="status">loading…</div></div>
        </div>
        <div class="panel block" style="margin-top:14px">
          <div class="audit-head">
            <h3>Audit trail · hash-chained</h3>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
              <span id="auditVerifyOut2" class="status">not verified yet</span>
              <button class="btn secondary" id="auditVerify2">Verify audit log</button>
            </div>
          </div>
          <div class="audit-filters">
            <select id="auditRole"><option value="">All roles</option></select>
            <select id="auditState">
              <option value="">All outcomes</option>
              <option value="false">Allowed / indexed</option>
              <option value="true">Refused</option>
            </select>
            <select id="auditEndpoint">
              <option value="">All endpoints</option>
              <option value="/ask">/ask</option>
              <option value="/agent">/agent</option>
              <option value="/ingest">/ingest</option>
              <option value="/cohort">/cohort</option>
              <option value="/notes/retract">/notes/retract</option>
              <option value="/patients/handoff">/patients/handoff</option>
              <option value="/retrieval/compare">/retrieval/compare</option>
              <option value="/consults">/consults</option>
              <option value="/consults/redeem">/consults/redeem</option>
              <option value="/consults/revoke">/consults/revoke</option>
              <option value="/patients/fhir">/patients/fhir</option>
              <option value="/patients/access-ledger">/patients/access-ledger</option>
              <option value="/consents/hold">/consents/hold</option>
              <option value="/consents/release">/consents/release</option>
            </select>
            <select id="auditLimit">
              <option value="20">last 20</option>
              <option value="50" selected>last 50</option>
              <option value="100">last 100</option>
            </select>
            <button class="btn secondary" id="auditRefresh">Refresh</button>
          </div>
          <div id="auditSummary" class="status"></div>
          <div id="auditTable"></div>
        </div>
      </div>
    </section>
  </main>
</div>

<div class="modal-bg hidden" id="ingestModal">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h2>Add a clinical note</h2>
      <button class="btn secondary" id="closeIngest">Close</button>
    </div>
    <p class="hint">Paste or load a note for a patient in your scope. Direct identifiers are stripped and scanned
      <b>before</b> embedding; only the de-identified text is stored in ChromaDB and sent to the model.</p>
    <div class="modal-row">
      <div>
        <label for="ingPatient">Patient in scope</label>
        <select id="ingPatient"></select>
      </div>
      <div>
        <label for="ingType">Document type</label>
        <select id="ingType">
          <option value="Progress note">Progress note</option>
          <option value="Discharge summary">Discharge summary</option>
          <option value="Radiology report">Radiology report</option>
          <option value="Care plan">Care plan</option>
          <option value="Clinical note">Clinical note</option>
        </select>
      </div>
    </div>
    <label for="ingText">Note text</label>
    <textarea id="ingText" placeholder="Patient: Jordan A. Example | SSN: 123-45-6789 | DOB: 04/12/1980 | Phone: (555) 123-4567 | Address: 42 Maple Ave, Springfield&#10;Progress note. Treatment plan includes empagliflozin. Visit date 2026-12-01."></textarea>
    <div class="modal-row" style="margin-top:6px">
      <label class="file-label" for="ingFile">Load .txt / .md file</label>
      <input type="file" id="ingFile" accept=".txt,.md,text/plain,text/markdown" style="display:none">
      <button class="btn secondary" id="ingSample" type="button">Load sample note</button>
      <button class="btn secondary" id="ingPreview" type="button">Preview de-identification</button>
    </div>
    <div id="ingPreviewBox" class="ing-result hidden"></div>
    <div id="ingResult" class="ing-result hidden"></div>
    <div class="modal-actions">
      <button class="btn secondary" id="cancelIngest">Cancel</button>
      <button class="btn" id="ingSubmit">De-identify &amp; index</button>
    </div>
    <details class="fhir-import" id="fhirImport">
      <summary>FHIR R4 Bundle import (JSON)</summary>
      <p class="hint">Paste a FHIR R4 Bundle or a single Condition / Observation / Encounter / Medication resource.
        Only clinical fields are mapped; Patient identity fields are skipped. The generated note still passes through
        de-identification and the residual-PII scan before anything is indexed.</p>
      <textarea id="fhirText" placeholder='{"resourceType":"Bundle","type":"collection","entry":[{"resource":{"resourceType":"Condition","code":{"text":"Type 2 diabetes"}}}]}'></textarea>
      <div class="modal-row">
        <label class="file-label" for="fhirFile">Load .json file</label>
        <input type="file" id="fhirFile" accept=".json,application/json" style="display:none">
        <button class="btn secondary" id="fhirPreview" type="button">Preview FHIR import</button>
        <button class="btn" id="fhirSubmit" type="button">De-identify &amp; index FHIR</button>
      </div>
      <div id="fhirBox" class="ing-result hidden"></div>
    </details>
  </div>
</div>

<script>
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const citeHtml = (s) => esc(s).replace(/\b(?:doc|mix)_[A-Za-z0-9_]+(?:__\d+)?\b/g, '<span class="cite">$&</span>');

function downloadBlob(text, filename, mime) {
  const blob = new Blob([text], {type: mime || 'text/plain;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

let authKey = null;
let authRequired = false;
let isOperator = false;
let activeRole = null;
let sessionId = null;
let patientsInScope = [];
let lastIngestPatient = null;
let lastExamples = [];
let selectedPatient = null;
let chartSeq = 0;
let healthInfo = null;
let rolesLoaded = false;
let lastCohort = null;
let cohortRole = null;
let rolesCatalog = [];
let lastConsults = null;
let lastAuditInsights = null;

const SAMPLE_NOTE = 'Patient: Jordan A. Example | SSN: 123-45-6789 | DOB: 04/12/1980 | Phone: (555) 123-4567 | Address: 42 Maple Ave, Springfield\nProgress note. The patient was diagnosed with type 2 diabetes mellitus. Visit date 2026-12-19. Treatment plan includes empagliflozin 10 mg daily. Lab summary: hemoglobin A1c 6.9.';

function newSessionId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return 'sess-' + Math.random().toString(36).slice(2) + Date.now().toString(36);
}

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (authKey) headers['Authorization'] = 'Bearer ' + authKey;
  if (opts.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
  const r = await fetch(path, Object.assign({}, opts, {headers}));
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) {
    const detail = data && (data.detail || data.message) ? (data.detail || data.message) : ('HTTP ' + r.status);
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

function isViewActive(name) {
  const v = $('view-' + name);
  return !!(v && v.classList.contains('active'));
}

function showView(name) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
  if (name === 'privacy') { loadPrivacy(); loadAuditConsole(); }
  if (name === 'patients') { renderPtList(); }
  if (name === 'cohort' && (!lastCohort || cohortRole !== activeRole)) { loadCohort(); }
  if (name === 'consults') { populateConsultTargets(); loadConsults(); }
  if (name === 'retrieval') { renderLabExamples(); }
}

function updateRoleChip() {
  $('roleChip').textContent = isOperator ? 'operator · audit' : (activeRole ? ('role: ' + activeRole) : 'no role selected');
}

function updateRoleInfo() {
  if (isOperator) {
    $('roleinfo').innerHTML = '<b>Operator session</b> · global audit and privacy views. Team-scoped actions require a care-team key.';
  } else if (authRequired) {
    const hasRole = !healthInfo || healthInfo.role_auth !== false;
    const hasOp = !!(healthInfo && healthInfo.operator_auth);
    const hasKnowledgeOnly = !!(healthInfo && healthInfo.knowledge_auth && !hasRole && !hasOp);
    let msg;
    if (activeRole) {
      msg = 'Signed in as <b>' + esc(activeRole) + '</b>. Scope is bound to this key on the server.';
    } else if (hasKnowledgeOnly) {
      msg = 'This server has knowledge-library keys only; the clinical workspace is locked. Use POST /search or configure role/operator keys.';
    } else if (!hasRole && hasOp) {
      msg = 'Sign in with an operator key for global audit and privacy views.';
    } else {
      msg = 'Sign in with the access key for your care team' +
        (hasOp ? ' (or an operator key for global audit views).' : '.');
    }
    $('roleinfo').innerHTML = msg;
  } else {
    $('roleinfo').textContent = 'Scope is enforced inside the ChromaDB query and the guards.';
  }
}

function canManageConsents() {
  return !authRequired || isOperator;
}

function applyConsoleVisibility() {
  const show = canManageConsents();
  ['consentPanel', 'ledgerPanel'].forEach(id => {
    const el = $(id);
    if (el) el.classList.toggle('hidden', !show);
  });
}

function updateAuthControls() {
  const box = $('loginBox'), btn = $('logoutBtn');
  if (!box || !btn) return;
  if (!authRequired) {
    box.classList.add('hidden');
    btn.classList.add('hidden');
    return;
  }
  const signedIn = !!(activeRole || isOperator);
  box.classList.toggle('hidden', signedIn);
  btn.classList.toggle('hidden', !signedIn);
  if (signedIn && $('accessKey')) $('accessKey').value = '';
}

function applyOperatorMode() {
  document.body.classList.toggle('operator-mode', isOperator);
  if ($('operatorBanner')) $('operatorBanner').classList.toggle('hidden', !isOperator);
  applyConsoleVisibility();
  updateRoleChip();
  updateRoleInfo();
  updateAuthControls();
}

function logout() {
  authKey = null;
  activeRole = null;
  isOperator = false;
  rolesCatalog = [];
  lastCohort = null;
  cohortRole = null;
  lastConsults = null;
  selectedPatient = null;
  patientsInScope = [];
  chartSeq++;
  $('accessKey').value = '';
  $('loginMsg').textContent = '';
  applyOperatorMode();
  clearChart();
  resetConversation();
  renderPtList();
  if ($('cohortResults')) $('cohortResults').innerHTML = '<div class="empty-chart" style="padding:7vh 6vw;padding-left:0;padding-right:0">Sign in as a care-team role to run a cohort search.</div>';
  $('examples').innerHTML = '';
  showView('chat');
  loadHealth();
}

async function loadHealth() {
  try {
    const h = await api('/health');
    healthInfo = h;
    authRequired = !!h.auth_required;
    applyConsoleVisibility();
    const authLabel = authRequired
      ? [h.role_auth !== false ? 'role access key' : '',
         h.operator_auth ? 'operator key' : '',
         (h.knowledge_auth && h.role_auth === false && !h.operator_auth)
           ? 'knowledge-library key only (clinical UI locked)' : ''].filter(Boolean).join(' + ')
      : 'local demo (role selector)';
    $('health').innerHTML = '<span class="dot"></span>online · <b>' + esc(h.n_chunks) + '</b> chunks · <b>' +
      esc(h.roles) + '</b> roles<br><span class="kv">' + esc(h.llm) + ' · ' + esc(h.collection) + '</span>' +
      '<br>retrieval: <b>' + esc((h.retrieval_modes || []).join(' / ')) + '</b>' +
      (h.rerank_available ? ' · rerank ready' : '') +
      '<br>auth: <b>' + esc(authLabel) + '</b>';
    renderLabModes();
    if (authRequired) {
      $('role').classList.add('hidden');
      updateAuthControls();
      if (!activeRole && !isOperator) {
        $('roleinfo').textContent = (h.knowledge_auth && h.role_auth === false && !h.operator_auth)
          ? 'This server has knowledge-library keys only; the clinical workspace is locked.'
          : ((h.role_auth === false && h.operator_auth)
            ? 'Sign in with an operator key for global audit and privacy views.'
            : ('Sign in with the access key for your care team' + (h.operator_auth ? ' (or an operator key for global audit views).' : '.')));
      }
    } else if (!rolesLoaded) {
      updateAuthControls();
      await loadRoles();
    }
    loadPrivacy(); loadAuditRecent();
  } catch (e) {
    $('health').innerHTML = '<span class="dot" style="background:#d92d20"></span>unreachable';
  }
}

async function login() {
  const key = $('accessKey').value.trim();
  if (!key) { $('loginMsg').textContent = 'enter an access key'; return; }
  authKey = key;
  try {
    const me = await api('/auth/me');
    if (me.operator) {
      isOperator = true;
      activeRole = null;
      $('loginMsg').innerHTML = '<b style="color:var(--green)">signed in as operator</b>';
      $('loginBox').classList.add('hidden');
      applyOperatorMode();
      loadRolesCatalog();
      showView('privacy');
      loadPrivacy(); loadAuditRecent(); loadAuditConsole();
      return;
    }
    isOperator = false;
    activeRole = me.role;
    applyOperatorMode();
    loadRolesCatalog();
    $('loginMsg').innerHTML = '<b style="color:var(--green)">signed in as ' + esc(activeRole) + '</b>';
    $('loginBox').classList.add('hidden');
    await afterRoleChanged();
    loadPrivacy(); loadAuditRecent(); loadAuditMonitor();
  } catch (e) {
    authKey = null;
    isOperator = false;
    applyOperatorMode();
    $('loginMsg').textContent = 'sign-in failed: ' + e.message;
  }
}

async function loadRolesCatalog() {
  try {
    const d = await api('/roles');
    rolesCatalog = (d.roles || []).map(r => r.role);
    populateConsultTargets();
  } catch (e) { rolesCatalog = []; }
}

async function loadRoles() {
  const d = await api('/roles');
  const sel = $('role');
  sel.innerHTML = d.roles.map(r => '<option value="' + esc(r.role) + '">' + esc(r.role) +
    ' · ' + esc(r.scope_size) + ' patients</option>').join('');
  sel.value = d.roles.some(r => r.role === 'team_a') ? 'team_a' : d.roles[0].role;
  populateAuditRoles(d.roles.map(r => r.role));
  rolesCatalog = d.roles.map(r => r.role);
  populateConsultTargets();
  rolesLoaded = true;
  await roleChanged();
}

async function roleChanged() {
  if (authRequired) return;
  activeRole = $('role').value;
  await afterRoleChanged();
}

async function afterRoleChanged() {
  updateRoleChip();
  updateRoleInfo();
  selectedPatient = null;
  chartSeq++;
  clearChart();
  lastCohort = null;
  cohortRole = null;
  lastConsults = null;
  if ($('cohortAnalytics')) { $('cohortAnalytics').classList.add('hidden'); $('cohortAnalytics').innerHTML = ''; }
  $('cohortResults').innerHTML = '<div class="empty-chart" style="padding:7vh 6vw;padding-left:0;padding-right:0">Choose filters and run a search.</div>';
  if ($('consultCreated')) { $('consultCreated').classList.add('hidden'); $('consultCreated').innerHTML = ''; }
  if ($('consultBundle')) { $('consultBundle').classList.add('hidden'); $('consultBundle').innerHTML = ''; }
  if ($('consultRedeemMsg')) $('consultRedeemMsg').textContent = '';
  if ($('consultMsg')) $('consultMsg').textContent = '';
  populateConsultTargets();
  resetConversation();
  await loadExamples();
  await loadPatients();
  loadPrivacy();
  loadAuditRecent();
  if (isViewActive('privacy')) loadAuditConsole();
  if (isViewActive('cohort')) loadCohort();
  if (isViewActive('consults')) loadConsults();
}

function resetConversation() {
  sessionId = newSessionId();
  $('privacyGauge').classList.add('hidden');
  $('msgs').innerHTML = '<div class="welcome" id="welcome"><b>Ask a question about a patient in your care team\'s scope.</b><br>' +
    'Try the examples on the left, add a fresh clinical note, then ask a follow-up question in the same thread. ' +
    'Questions about patients outside your role are refused before retrieval; every request is written to the local audit log.</div>';
}

async function loadExamples() {
  if (!activeRole) return;
  try {
    const ex = await api('/examples?role=' + encodeURIComponent(activeRole));
    lastExamples = ex.examples || [];
    $('examples').innerHTML = lastExamples.map((x, i) => '<button class="ex" data-i="' + i + '"><small>' +
      esc(x.label) + '</small>' + esc(x.question) + '</button>').join('');
    $('examples').querySelectorAll('button.ex').forEach(b => {
      b.onclick = () => { showView('chat'); $('q').value = lastExamples[+b.dataset.i].question; send(); };
    });
    renderLabExamples();
  } catch (e) { $('examples').textContent = 'could not load examples'; }
}

function renderLabExamples() {
  const box = $('labExamples');
  if (!box) return;
  if (!lastExamples.length) { box.innerHTML = ''; return; }
  box.innerHTML = lastExamples.slice(0, 5).map((x, i) =>
    '<button class="chip" data-i="' + i + '">' + esc(x.label) + '</button>').join('');
  box.querySelectorAll('button.chip').forEach(b => {
    b.onclick = () => { $('labQ').value = lastExamples[+b.dataset.i].question; $('labPatient').value = ''; };
  });
}

async function loadPatients() {
  if (!activeRole) return;
  try {
    const d = await api('/patients?role=' + encodeURIComponent(activeRole));
    patientsInScope = d.patients || [];
    const sel = $('ingPatient');
    sel.innerHTML = patientsInScope.map(p => '<option value="' + esc(p) + '">' + esc(p) + '</option>').join('');
    if (lastIngestPatient && patientsInScope.includes(lastIngestPatient)) sel.value = lastIngestPatient;
    if (sel.options.length) $('ingPatient').value = sel.value;
    const labSel = $('labPatient');
    const prevLab = labSel.value;
    labSel.innerHTML = '<option value="">Whole role scope (' + patientsInScope.length + ' patients)</option>' +
      patientsInScope.map(p => '<option value="' + esc(p) + '">' + esc(p) + '</option>').join('');
    labSel.value = (prevLab && patientsInScope.includes(prevLab)) ? prevLab : '';
    const cpSel = $('consultPatient');
    if (cpSel) {
      const prevCp = cpSel.value;
      cpSel.innerHTML = patientsInScope.length
        ? patientsInScope.map(p => '<option value="' + esc(p) + '">' + esc(p) + '</option>').join('')
        : '<option value="">No patients in scope</option>';
      const wanted = (prevCp && patientsInScope.includes(prevCp)) ? prevCp
        : ((selectedPatient && patientsInScope.includes(selectedPatient)) ? selectedPatient : (patientsInScope[0] || ''));
      if (wanted) cpSel.value = wanted;
    }
    if (selectedPatient && !patientsInScope.includes(selectedPatient)) { selectedPatient = null; clearChart(); }
    const heldNote = $('ptHeldNotice');
    if (heldNote) heldNote.textContent = d.held_count
      ? (d.held_count + ' patient(s) in this role are excluded from AI processing by an operator consent hold.')
      : '';
    renderPtList();
  } catch (e) { patientsInScope = []; renderPtList(); }
}

function renderPtList() {
  const box = $('ptList');
  if (!box) return;
  const q = ($('ptSearch') && $('ptSearch').value ? $('ptSearch').value : '').trim().toLowerCase();
  const shown = patientsInScope.filter(p => !q || p.toLowerCase().includes(q));
  $('ptCount').textContent = shown.length === patientsInScope.length ? String(patientsInScope.length) : (shown.length + ' / ' + patientsInScope.length);
  if (!patientsInScope.length) {
    box.innerHTML = '<div class="status" style="padding:12px">Sign in or choose a role to list authorized patients.</div>';
    return;
  }
  if (!shown.length) { box.innerHTML = '<div class="status" style="padding:12px">No patient id matches the filter.</div>'; return; }
  box.innerHTML = shown.map(p => '<button class="pt-item' + (p === selectedPatient ? ' active' : '') +
    '" data-pid="' + esc(p) + '">' + esc(p) + '</button>').join('');
  box.querySelectorAll('button.pt-item').forEach(b => { b.onclick = () => selectPatient(b.dataset.pid); });
}

function clearChart() {
  const pane = $('ptChart');
  if (!pane) return;
  pane.innerHTML = '<div class="empty-chart"><b>Patient workbench</b><br>Only patients in the active role\'s scope are listed.<br>Select a patient to view their structured chart with source citations.</div>';
}

function selectPatient(pid) {
  selectedPatient = pid;
  renderPtList();
  loadChart(pid);
}

async function loadChart(pid) {
  if (!activeRole) return;
  const seq = ++chartSeq;
  $('ptChart').innerHTML = '<div class="status" style="padding:20px">Loading chart for <b>' + esc(pid) + '</b>…</div>';
  try {
    const c = await api('/patients/' + encodeURIComponent(pid) + '/chart?role=' + encodeURIComponent(activeRole));
    if (seq !== chartSeq) return;
    renderChart(c);
  } catch (e) {
    if (seq !== chartSeq) return;
    $('ptChart').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
  }
}

const FIELD_LABELS = {diagnosis: 'Diagnosis', drug: 'Medications', size: 'Lesion size', side: 'Side', visit: 'Visit dates', lab: 'Lab values'};

function renderFieldEntries(entries) {
  if (!entries || !entries.length) return '<div class="muted">Not found in authorized records</div>';
  return entries.map(e => '<div class="val-row"><span class="val">' + esc(e.value) + '</span> ' +
    '<span class="cite">' + esc(e.chunk_id || '') + '</span></div>').join('');
}

function labTrendSvg(s) {
  const pts = s.points || [];
  if (pts.length < 2) return '';
  const vals = pts.map(p => Number(p.value));
  const min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
  const W = 240, H = 58, P = 10;
  const span = (max - min) || 1;
  const coords = pts.map((p, i) => {
    const x = P + (i * (W - 2 * P)) / (pts.length - 1);
    const y = (max === min) ? (H / 2) : (H - P - ((Number(p.value) - min) / span) * (H - 2 * P));
    return [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
  });
  const poly = coords.map(c => c.join(',')).join(' ');
  const dots = pts.map((p, i) => '<circle cx="' + coords[i][0] + '" cy="' + coords[i][1] +
    '" r="3.2" fill="#0e7c86" stroke="#fff" stroke-width="1.5"><title>' +
    esc((p.raw || p.value) + ' · ' + (p.chunk_id || '')) + '</title></circle>').join('');
  return '<svg class="lab-spark" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Lab trend">' +
    '<polyline points="' + poly + '" fill="none" stroke="#0e7c86" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
    dots + '<text x="' + P + '" y="' + (H - 1) + '" font-size="8" fill="#66788a">' + esc(min) +
    '</text><text x="' + (W - P) + '" y="' + (H - 1) + '" text-anchor="end" font-size="8" fill="#66788a">' +
    esc(max) + '</text></svg>';
}

function renderLabCard(s) {
  const pts = s.points || [];
  const latest = pts.length ? pts[pts.length - 1] : null;
  const deltaTxt = (pts.length >= 2 && s.delta != null)
    ? ('Δ ' + (s.delta > 0 ? '+' : '') + s.delta + (s.unit ? (' ' + s.unit) : '')) : '';
  const raw = pts.map(p => esc(p.raw || p.value) + ' <span class="cite">' + esc(p.chunk_id || '') + '</span>').join(' · ');
  return '<div class="lab-card"><div class="lab-head"><b>' + esc(s.name) + '</b>' +
    '<span class="small muted">' + esc(pts.length) + ' observation(s)</span></div>' +
    '<div class="lab-value">' + esc(latest ? latest.value : '—') + ' <span class="small muted">' + esc(s.unit || '') + '</span>' +
    (deltaTxt ? ' <span class="lab-delta">' + esc(deltaTxt) + '</span>' : '') + '</div>' +
    (s.comparable ? labTrendSvg(s) : '<div class="small muted">Units differ across records; review raw values below.</div>') +
    '<div class="small muted">' + raw + '</div></div>';
}

function timelineEventHtml(ev) {
  const type = ev.type || 'finding';
  const dateTxt = ev.date
    ? esc(ev.date) + (ev.date_anchored ? '<span class="anchor">~ earliest visit</span>' : '')
    : '<span class="muted">undated</span>';
  const delta = ev.delta_from_prev != null
    ? '<span class="ct-delta ' + (ev.delta_from_prev > 0 ? 'up' : (ev.delta_from_prev < 0 ? 'down' : '')) +
      '">Δ ' + (ev.delta_from_prev > 0 ? '+' : '') + esc(ev.delta_from_prev) + '</span>'
    : '';
  const detail = ev.detail && ev.detail !== ev.title
    ? '<div class="ct-detail">' + esc(ev.detail) + '</div>' : '';
  return '<div class="ct-item" data-type="' + esc(type) + '">' +
    '<div class="ct-date">' + dateTxt + '</div>' +
    '<div class="ct-rail"><span class="ct-dot"></span></div>' +
    '<div class="ct-card"><div class="ct-head"><span class="ct-badge ' + esc(type) + '">' +
    esc(ev.label || ev.kind || type) + '</span><b>' + esc(ev.title || '') + '</b>' + delta +
    ' <span class="cite">' + esc(ev.chunk_id || '') + '</span></div>' + detail + '</div></div>';
}

function renderCareTimeline(c) {
  const tl = c.timeline || [];
  if (!tl.length) {
    return '<div class="chart-section"><h3>Care timeline</h3>' +
      '<div class="muted">No structured or dated events found in authorized records.</div></div>';
  }
  const s = c.timeline_summary || {};
  const chips = [['all', 'All'], ['visit', 'Visits'], ['lab', 'Labs'], ['medication', 'Meds'], ['finding', 'Findings']];
  return '<div class="chart-section"><div class="tl-toolbar"><h3 style="margin:0">Care timeline ' +
    '<span class="muted" style="text-transform:none;letter-spacing:0">(' + esc(s.n_events || tl.length) +
    ' events · ' + esc(s.n_dated || 0) + ' dated)</span></h3>' +
    '<div class="tl-chips" id="tlChips">' + chips.map((ch, i) =>
      '<button class="tl-chip' + (i === 0 ? ' active' : '') + '" data-tl="' + ch[0] + '">' + ch[1] + '</button>').join('') +
    '</div></div><div class="ct-list" id="careTimeline">' + tl.map(timelineEventHtml).join('') + '</div>' +
    '<div class="small muted" style="margin-top:8px">' + esc(s.note || '') + '</div></div>';
}

function renderChart(c) {
  const fields = c.fields || {};
  const insights = c.insights || {consistent: true, variants: []};
  const variantMap = {};
  (insights.variants || []).forEach(v => { variantMap[v.field] = v; });
  const cards = ['diagnosis', 'drug', 'size', 'side', 'lab'].map(f =>
    '<div class="field-card' + (variantMap[f] ? ' has-variant' : '') + '"><h4>' + esc(FIELD_LABELS[f]) +
    (variantMap[f] ? ' <span class="badge amber">' + esc(variantMap[f].n_values) + ' values</span>' : '') +
    '</h4>' + renderFieldEntries(fields[f]) + '</div>').join('');
  const insightHtml = (insights.variants && insights.variants.length)
    ? '<div class="insight-banner warn"><b>Record variants need review</b> · ' +
      insights.variants.map(v => esc(v.label) + ' has <b>' + esc(v.n_values) + '</b> values: ' + esc((v.values || []).join(', '))).join(' · ') +
      '<br><span class="small">' + esc(insights.note || '') + '</span></div>'
    : '<div class="insight-banner ok"><b>Structured fields consistent</b> · no conflicting values found for single-valued fields (diagnosis, lesion side, lesion size) across the authorized records.</div>';
  const labSeries = c.lab_series || [];
  const labHtml = labSeries.length
    ? '<div class="chart-section"><h3>Lab observations <span class="muted" style="text-transform:none;letter-spacing:0">(parsed from cited values)</span></h3><div class="lab-grid">' +
      labSeries.map(renderLabCard).join('') + '</div></div>'
    : '';
  const chunks = c.chunks || [];
  const sources = chunks.length
    ? chunks.map((ch, i) => '<details class="chunk-card"' + (i === 0 ? ' open' : '') + '><summary><span class="cite">' +
        esc(ch.chunk_id) + '</span> <span class="muted small">doc ' + esc(ch.doc_id || '') + '</span>' +
        (ch.kind === 'ingested' ? ' <span class="badge amber">live ingested</span>' : '') +
        (ch.doc_type ? ' <span class="mini-chip">' + esc(ch.doc_type) + '</span>' : '') +
        (ch.source === 'fhir_import' ? ' <span class="badge green">FHIR import</span>' : '') + '</summary>' +
        '<div class="chunk-text">' + esc((ch.text || '').slice(0, 1000)) + '</div>' +
        (ch.kind === 'ingested' && ch.doc_id ? '<div style="margin-top:8px"><button class="btn secondary retract-note" data-doc="' +
          esc(ch.doc_id) + '">Retract this note</button></div>' : '') + '</details>').join('')
    : '<div class="muted">No authorized chunk text returned.</div>';
  const liveNotes = c.live_notes || [];
  const liveSummary = c.live_notes_summary || {};
  const liveHtml = liveNotes.length
    ? '<div class="chart-section"><h3>Live notes &amp; imports <span class="muted" style="text-transform:none;letter-spacing:0">(' +
        esc(liveSummary.n_notes != null ? liveSummary.n_notes : liveNotes.length) + ' document(s) · ' +
        esc(liveSummary.n_live_chunks || 0) + ' chunk(s) · ' + esc(liveSummary.n_corpus_chunks || 0) +
        ' corpus chunk(s))</span></h3><div class="note-list" id="liveNotes">' +
        liveNotes.map(n => {
          const fmt = (n.ingested_utc || '').replace('T', ' ').replace('Z', ' UTC');
          const srcBadge = n.source === 'fhir_import'
            ? '<span class="badge green">FHIR R4 import</span>'
            : '<span class="badge amber">clinical note</span>';
          const fhirExtra = n.source === 'fhir_import' && n.fhir_fields != null
            ? ' · ' + esc(n.fhir_fields) + ' mapped field(s)' : '';
          return '<div class="note-item" data-doc="' + esc(n.doc_id) + '"><div class="note-head"><div>' +
            srcBadge + ' <b class="cite">' + esc(n.doc_id) + '</b></div>' +
            '<button class="btn secondary tiny retract-note" data-doc="' + esc(n.doc_id) + '">Retract note</button></div>' +
            '<div class="note-meta"><span>' + esc(n.doc_type || 'clinical_note') + '</span><span>· ' +
            esc(n.n_chunks || 0) + ' chunk(s)</span><span>· ' + esc(fmt || 'time unavailable') + '</span>' +
            fhirExtra + '</div>' +
            (n.preview ? '<div class="note-preview">' + esc(n.preview) + '</div>' : '') + '</div>';
        }).join('') + '</div></div>'
    : '';
  $('ptChart').innerHTML =
    '<div class="chart-head"><div><h2 style="margin:0;font-size:20px">Patient ' + esc(c.patient_id) + '</h2>' +
    '<div class="status" style="margin-top:4px">Role <b>' + esc(c.role) + '</b> · <span class="badge green">in role scope</span> · ' +
    esc(c.n_chunks) + ' authorized chunk(s) loaded</div></div>' +
    '<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn" id="chartAsk">Ask in chat</button>' +
    '<button class="btn secondary" id="chartLab">Test in retrieval lab</button>' +
    '<button class="btn secondary" id="chartHandoff">Copy handoff</button>' +
    '<button class="btn secondary" id="chartExport">Download chart JSON</button>' +
    '<button class="btn secondary" id="chartFhir">Download FHIR R4</button>' +
    '<button class="btn secondary" id="chartConsult">Share consult</button></div></div>' +
    '<div id="chartHandoffMsg" class="status" style="margin-top:4px"></div>' +
    insightHtml +
    '<div class="field-grid">' + cards + '</div>' +
    renderCareTimeline(c) +
    labHtml +
    liveHtml +
    '<div class="chart-section"><h3>Authorized source chunks <span class="muted" style="text-transform:none;letter-spacing:0">(de-identified)</span></h3>' + sources + '</div>';
  $('chartAsk').onclick = () => { showView('chat'); $('q').value = 'Summarize patient ' + c.patient_id; send(); };
  $('chartConsult').onclick = () => openConsultForPatient(c.patient_id);
  $('chartExport').onclick = () => {
    const payload = Object.assign({export_format: 'medvault-chart-v1', exported_utc: new Date().toISOString()}, c);
    downloadBlob(JSON.stringify(payload, null, 2), 'medvault_' + c.patient_id + '_deidentified_chart.json', 'application/json');
    $('chartHandoffMsg').textContent = 'De-identified chart JSON downloaded (authorized scope only, citation-backed).';
  };
  $('chartFhir').onclick = async () => {
    const btn = $('chartFhir');
    btn.disabled = true;
    $('chartHandoffMsg').textContent = 'building de-identified FHIR R4 bundle…';
    try {
      const b = await api('/patients/' + encodeURIComponent(c.patient_id) + '/fhir?role=' + encodeURIComponent(c.role));
      downloadBlob(JSON.stringify(b, null, 2), 'medvault_' + c.patient_id + '_fhir_r4.json', 'application/fhir+json');
      $('chartHandoffMsg').textContent = 'FHIR R4 bundle downloaded (' + ((b.entry || []).length) +
        ' resources, de-identified, residual PII scan passed; export audited).';
      loadAuditRecent();
      if (isViewActive('privacy')) loadAuditConsole();
    } catch (e) {
      $('chartHandoffMsg').textContent = 'FHIR export failed: ' + (e.message || e);
    }
    btn.disabled = false;
  };
  document.querySelectorAll('#tlChips .tl-chip').forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll('#tlChips .tl-chip').forEach(b => b.classList.toggle('active', b === btn));
      const want = btn.dataset.tl;
      document.querySelectorAll('#careTimeline .ct-item').forEach(el => {
        el.classList.toggle('hidden', want !== 'all' && el.dataset.type !== want);
      });
    };
  });
  $('chartLab').onclick = () => {
    $('labQ').value = 'What diagnosis and treatment plan are recorded for patient ' + c.patient_id + '?';
    $('labPatient').value = c.patient_id;
    showView('retrieval');
    runRetrievalCompare();
  };
  $('chartHandoff').onclick = async () => {
    const btn = $('chartHandoff');
    btn.disabled = true;
    try {
      const h = await api('/patients/' + encodeURIComponent(c.patient_id) + '/handoff?role=' + encodeURIComponent(c.role));
      const text = h.markdown || '';
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text; document.body.appendChild(ta); ta.select();
        document.execCommand('copy'); ta.remove();
      }
      $('chartHandoffMsg').textContent = 'Handoff summary copied (' + (h.citations || []).length + ' citations, export audited).';
      loadAuditRecent();
    } catch (e) {
      $('chartHandoffMsg').textContent = 'Handoff failed: ' + (e.message || e);
    }
    btn.disabled = false;
  };
  document.querySelectorAll('#ptChart .retract-note').forEach(btn => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      const docId = btn.dataset.doc;
      if (!docId || !confirm('Retract ' + docId + ' from the live index? This removes its chunks from ChromaDB and records an audit entry.')) return;
      btn.disabled = true;
      try {
        await api('/notes/' + encodeURIComponent(docId) + '/retract?role=' + encodeURIComponent(c.role), {method: 'POST'});
        await loadChart(c.patient_id);
        await loadPatients();
        lastCohort = null;
        loadPrivacy(); loadAuditRecent();
        if (isViewActive('privacy')) loadAuditConsole();
      } catch (e) {
        $('chartHandoffMsg').textContent = 'Retract failed: ' + (e.message || e);
        btn.disabled = false;
      }
    };
  });
}

function populateAuditRoles(roles) {
  const sel = $('auditRole');
  if (!sel) return;
  const cur = sel.value;
  sel.innerHTML = '<option value="">All roles</option>' + (roles || []).map(r =>
    '<option value="' + esc(r) + '">' + esc(r) + '</option>').join('');
  sel.value = (roles || []).includes(cur) ? cur : '';
}

function updatePrivacyGauge(pc) {
  if (!pc || !pc.scope_size) { $('privacyGauge').classList.add('hidden'); return; }
  $('privacyGauge').classList.remove('hidden');
  const pct = Math.max(2, Math.min(100, Math.round((pc.candidate_patients || 0) * 100 / pc.scope_size)));
  const fill = $('gaugeFill');
  fill.style.width = pct + '%';
  fill.className = 'gauge-fill ' + (pc.risk_level || 'none');
  $('gaugeValue').textContent = pc.candidate_patients + ' / ' + pc.scope_size + ' patients';
  const fields = pc.disclosed_fields || {};
  const names = Object.keys(fields);
  const parts = names.map(f => '<b>' + esc(f) + '</b>: ' + esc((fields[f] || []).slice(0, 3).join(', ')));
  const label = pc.risk_level === 'critical' ? 'unique in scope'
    : (pc.risk_level === 'high' ? 'narrow set' : (pc.risk_level === 'medium' ? 'medium surface' : (pc.risk_level === 'low' ? 'broad overlap' : 'no facts yet')));
  $('gaugeDetail').innerHTML =
    'Risk <b>' + esc(pc.risk_level || 'none') + '</b> · ' + esc(label) +
    (pc.session_tracked ? ' · cumulative this thread (in-memory only)' : '') +
    (parts.length ? '<br>Disclosed in this thread: ' + parts.join(' · ') : '<br>No structured clinical facts disclosed yet.') +
    (pc.note ? ' <span class="muted">' + esc(pc.note) + '</span>' : '');
}

function fillCohortSelect(id, options, anyLabel) {
  const el = $(id);
  if (!el) return;
  const current = el.value || '';
  const list = options || [];
  el.innerHTML = '<option value="">' + esc(anyLabel) + '</option>' +
    list.map(v => '<option value="' + esc(v) + '">' + esc(v) + '</option>').join('');
  el.value = list.indexOf(current) >= 0 ? current : '';
}

function applyCohortFacets(d) {
  const f = d.facets || {};
  fillCohortSelect('cohortDiagnosis', f.diagnosis || [], 'Any diagnosis');
  fillCohortSelect('cohortDrug', f.drug || [], 'Any medication');
  const sides = (f.side && f.side.length) ? f.side : ['left', 'right', 'bilateral'];
  fillCohortSelect('cohortSide', sides, 'Any side');
}

function cohortEntries(row, field) {
  return (row.fields && row.fields[field]) || [];
}

function renderCohortAnalytics(d) {
  const box = $('cohortAnalytics');
  if (!box) return;
  const a = d.analytics || {};
  if (!d.n_matched) { box.classList.add('hidden'); box.innerHTML = ''; return; }
  box.classList.remove('hidden');
  const barBlock = (items, field) => {
    if (!items || !items.length) return '<div class="muted small">No values extracted.</div>';
    const max = Math.max.apply(null, items.map(x => x.count).concat([1]));
    return items.map(x => '<button class="viz-bar-row" data-viz-field="' + esc(field) + '" data-viz-value="' + esc(x.label) + '">' +
      '<span class="viz-bar-label" title="' + esc(x.label) + '">' + esc(x.label) + '</span>' +
      '<span class="viz-bar-track"><span class="viz-bar-fill" style="display:block;width:' +
      Math.max(4, Math.round((x.count || 0) * 100 / max)) + '%"></span></span>' +
      '<span class="viz-bar-num">' + esc(x.count) + '</span></button>').join('');
  };
  const sideColors = {left: '#0e7c86', right: '#7c3aed', bilateral: '#e08a00'};
  const sides = a.side || [];
  const sideTotal = sides.reduce((acc, x) => acc + (x.count || 0), 0) || 1;
  const sideHtml = sides.length
    ? '<div class="viz-side-track">' + sides.map(x => {
        const col = sideColors[String(x.label).toLowerCase()] || '#66788a';
        return '<span class="viz-side-seg" style="width:' + ((x.count || 0) * 100 / sideTotal).toFixed(1) +
          '%;background:' + col + '" title="' + esc(x.label + ': ' + x.count) + '"></span>';
      }).join('') + '</div><div class="viz-legend">' + sides.map(x => {
        const col = sideColors[String(x.label).toLowerCase()] || '#66788a';
        return '<span><i class="spark-dot" style="background:' + col + '"></i>' + esc(x.label) +
          ' <b>' + esc(x.count) + '</b> (' + Math.round((x.count || 0) * 100 / sideTotal) + '%)</span>';
      }).join('') + '</div>'
    : '<div class="muted small">No lesion side values.</div>';
  const months = a.visit_month || [];
  const mmax = Math.max.apply(null, months.map(x => x.count).concat([1]));
  const monthHtml = months.length
    ? '<div class="viz-cols">' + months.map(x => '<div class="viz-col" title="' + esc(x.label + ': ' + x.count) + '">' +
        '<div class="viz-col-bar" style="height:' + Math.max(4, Math.round((x.count || 0) * 74 / mmax)) + 'px"></div>' +
        '<div class="viz-col-label">' + esc(String(x.label).slice(2)) + '</div></div>').join('') + '</div>'
    : '<div class="muted small">No visit dates in matched rows.</div>';
  const sz = a.size_cm;
  const sizeHtml = sz ? '<div class="viz-summary"><span class="viz-pill">median ' + esc(sz.median) +
    ' cm</span><span class="viz-pill">mean ' + esc(sz.mean) + ' cm</span><span class="viz-pill">range ' +
    esc(sz.min) + '–' + esc(sz.max) + ' cm</span></div>' : '';
  box.innerHTML =
    '<div class="viz-card"><h4>Diagnosis mix · click to filter</h4>' + barBlock(a.diagnosis, 'diagnosis') + '</div>' +
    '<div class="viz-card"><h4>Medication mix · click to filter</h4>' + barBlock(a.drug, 'drug') + '</div>' +
    '<div class="viz-card"><h4>Lesion side distribution</h4>' + sideHtml + '</div>' +
    '<div class="viz-card"><h4>Visit months &amp; lesion size</h4>' + monthHtml + sizeHtml + '</div>';
  box.querySelectorAll('[data-viz-field]').forEach(btn => {
    btn.onclick = () => {
      const val = btn.dataset.vizValue;
      const sel = btn.dataset.vizField === 'diagnosis' ? $('cohortDiagnosis') : $('cohortDrug');
      if (!sel) return;
      if (!Array.from(sel.options).some(o => o.value === val)) {
        const opt = document.createElement('option'); opt.value = val; opt.textContent = val; sel.appendChild(opt);
      }
      sel.value = val;
      loadCohort();
    };
  });
}

function renderCohort(d) {
  const matched = d.n_matched || 0;
  const returned = d.n_returned || 0;
  $('cohortCount').textContent = returned + ' shown';
  $('cohortStats').innerHTML =
    '<div class="stat-card"><div class="label">authorized scope</div><div class="value">' + esc(d.scope_size) + '</div></div>' +
    '<div class="stat-card"><div class="label">matched</div><div class="value">' + esc(matched) + '</div></div>' +
    '<div class="stat-card"><div class="label">returned</div><div class="value">' + esc(returned) + '</div></div>' +
    '<div class="stat-card"><div class="label">query time</div><div class="value">' + esc(d.query_ms ?? 0) + ' ms</div></div>' +
    '<div class="stat-card"><div class="label">catalog cache</div><div class="value">' + esc(d.catalog_cache || '—') + '</div></div>';
  renderCohortAnalytics(d);
  const box = $('cohortResults');
  if (!returned) {
    box.innerHTML = '<div class="empty-chart" style="padding:6vh 6vw;padding-left:0;padding-right:0">No authorized patients match these filters.</div>';
    return;
  }
  const chip = (entries) => entries.length
    ? '<div class="chips">' + entries.slice(0, 4).map(e => '<span class="mini-chip" title="' + esc(e.chunk_id || '') + '">' + esc(e.value) + '</span>').join('') + '</div>'
    : '<span class="muted small">—</span>';
  box.innerHTML = '<div class="cohort-grid">' + (d.rows || []).map(r => {
    const pid = r.patient_id;
    const cites = [];
    (r.fields ? Object.keys(r.fields) : []).forEach(f => cohortEntries(r, f).forEach(e => {
      if (e.chunk_id && cites.indexOf(e.chunk_id) < 0) cites.push(e.chunk_id);
    }));
    const citeLine = cites.length ? '<div class="small muted" style="margin-top:6px">citations: ' + esc(cites.slice(0, 3).join(', ')) + (cites.length > 3 ? ' +' + (cites.length - 3) : '') + '</div>' : '';
    return '<div class="cohort-card">' +
      '<div class="cohort-card-head"><b>' + esc(pid) + '</b><span class="badge">' + esc(r.n_facts ?? 0) + ' facts</span></div>' +
      '<div class="kv-row"><span class="kv-label">Diagnosis</span>' + chip(cohortEntries(r, 'diagnosis')) + '</div>' +
      '<div class="kv-row"><span class="kv-label">Drug</span>' + chip(cohortEntries(r, 'drug')) + '</div>' +
      '<div class="kv-row"><span class="kv-label">Lesion</span>' + chip(cohortEntries(r, 'size').concat(cohortEntries(r, 'side'))) + '</div>' +
      '<div class="kv-row"><span class="kv-label">Visit</span>' + chip(cohortEntries(r, 'visit')) + '</div>' +
      '<div class="kv-row"><span class="kv-label">Lab</span>' + chip(cohortEntries(r, 'lab')) + '</div>' +
      citeLine +
      '<div class="card-actions">' +
        '<button class="btn secondary tiny" data-cohort-chart="' + esc(pid) + '">Open chart</button>' +
        '<button class="btn secondary tiny" data-cohort-ask="' + esc(pid) + '">Ask about</button>' +
      '</div></div>';
  }).join('') + '</div>';
  box.querySelectorAll('[data-cohort-chart]').forEach(b => {
    b.onclick = () => { showView('patients'); selectPatient(b.dataset.cohortChart); };
  });
  box.querySelectorAll('[data-cohort-ask]').forEach(b => {
    b.onclick = () => {
      showView('chat');
      $('q').value = 'Summarize the clinical course for patient ' + b.dataset.cohortAsk + '.';
      send();
    };
  });
}

function cohortPayload() {
  const num = id => { const v = $(id).value; return v === '' ? null : Number(v); };
  return {
    role: activeRole,
    diagnosis: $('cohortDiagnosis').value || '',
    drug: $('cohortDrug').value || '',
    side: $('cohortSide').value || '',
    min_size_cm: num('cohortMin'),
    max_size_cm: num('cohortMax'),
    visit_from: $('cohortFrom').value || '',
    visit_to: $('cohortTo').value || ''
  };
}

async function loadCohort() {
  if (!activeRole) {
    $('cohortResults').innerHTML = '<div class="status">Choose a role first.</div>';
    return;
  }
  $('cohortMsg').textContent = 'searching authorized scope…';
  try {
    const d = await api('/cohort', {method: 'POST', body: JSON.stringify(cohortPayload())});
    lastCohort = d;
    cohortRole = activeRole;
    applyCohortFacets(d);
    renderCohort(d);
    $('cohortMsg').textContent = d.truncated ? ('truncated at limit ' + d.limit) : '';
    loadPrivacy();
    loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    $('cohortMsg').innerHTML = '<span style="color:var(--red)">' + esc(e.message || e) + '</span>';
  }
}

function csvCell(v) {
  const s = String(v === null || v === undefined ? '' : v);
  return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

function exportCohortCsv() {
  if (!lastCohort || !(lastCohort.rows || []).length) { $('cohortMsg').textContent = 'run a cohort search first'; return; }
  const fields = ['diagnosis', 'drug', 'size', 'side', 'visit', 'lab'];
  const header = ['patient_id', 'n_facts'].concat(fields.map(f => f + '_values')).concat(fields.map(f => f + '_chunk_ids'));
  const lines = [header.join(',')];
  const vals = (r, f) => cohortEntries(r, f).map(e => e.value).join('; ');
  const ids = (r, f) => cohortEntries(r, f).map(e => e.chunk_id || '').filter(Boolean).join('; ');
  lastCohort.rows.forEach(r => {
    lines.push([r.patient_id, r.n_facts || 0].concat(fields.map(f => vals(r, f))).concat(fields.map(f => ids(r, f))).map(csvCell).join(','));
  });
  const blob = new Blob([lines.join('\n') + '\n'], {type: 'text/csv;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'medvault_cohort_' + (activeRole || 'role') + '.csv';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  $('cohortMsg').textContent = 'CSV exported (' + lastCohort.rows.length + ' rows)';
}

function copyCohortIds() {
  if (!lastCohort || !(lastCohort.rows || []).length) { $('cohortMsg').textContent = 'run a cohort search first'; return; }
  const text = lastCohort.rows.map(r => r.patient_id).join('\n');
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => { $('cohortMsg').textContent = 'copied ' + lastCohort.rows.length + ' patient IDs'; },
      () => { $('cohortMsg').textContent = 'clipboard unavailable'; });
  } else {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); $('cohortMsg').textContent = 'copied ' + lastCohort.rows.length + ' patient IDs'; }
    catch (e) { $('cohortMsg').textContent = 'clipboard unavailable'; }
    ta.remove();
  }
}

function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d.getTime()) ? String(iso) : d.toLocaleString();
}

function copyText(text, btn, okLabel) {
  const done = () => {
    if (!btn) return;
    const old = btn.textContent;
    btn.textContent = okLabel || 'Copied';
    setTimeout(() => { btn.textContent = old; }, 1400);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done, () => {});
    return;
  }
  const ta = document.createElement('textarea');
  ta.value = text; document.body.appendChild(ta); ta.select();
  try { document.execCommand('copy'); done(); } catch (e) {}
  ta.remove();
}

function populateConsultTargets() {
  const sel = $('consultToRole');
  if (!sel) return;
  const current = sel.value || '';
  const others = (rolesCatalog || []).filter(r => r !== activeRole);
  if (!others.length) {
    sel.innerHTML = '<option value="">No other role available</option>';
    return;
  }
  sel.innerHTML = others.map(r => '<option value="' + esc(r) + '">' + esc(r) + '</option>').join('');
  if (others.indexOf(current) >= 0) sel.value = current;
}

function openConsultForPatient(pid) {
  showView('consults');
  const cp = $('consultPatient');
  if (cp && pid) {
    if (!Array.from(cp.options).some(o => o.value === pid)) {
      const opt = document.createElement('option'); opt.value = pid; opt.textContent = pid; cp.appendChild(opt);
    }
    cp.value = pid;
  }
  populateConsultTargets();
  if ($('consultPurpose')) $('consultPurpose').focus();
}

function renderConsultLists(d) {
  const issued = d.issued || [], received = d.received || [];
  $('consultIssuedCount').textContent = String(issued.length);
  $('consultReceivedCount').textContent = String(received.length);
  const statusBadge = g => g.status === 'active' ? '<span class="badge green">active</span>'
    : (g.status === 'revoked' ? '<span class="badge red">revoked</span>' : '<span class="badge">expired</span>');
  if (!issued.length) {
    $('consultIssued').innerHTML = '<div class="status">No referrals issued by this role yet.</div>';
  } else {
    $('consultIssued').innerHTML = issued.map(g =>
      '<div class="consult-item"><div class="consult-item-head"><div><b>' + esc(g.patient_id) + '</b> → <b>' +
      esc(g.to_role) + '</b> ' + statusBadge(g) + '</div><div class="small muted">expires ' +
      esc(fmtTime(g.expires_utc)) + '</div></div>' +
      '<div class="small muted">purpose: ' + esc(g.purpose) + ' · fields: ' + esc((g.fields || []).join(', ')) +
      ' · opened ' + esc(g.redeem_count || 0) + '×</div>' +
      (g.status === 'active' ? '<div class="actions"><button class="btn secondary tiny" data-consult-revoke="' +
        esc(g.consult_id) + '">Revoke</button></div>' : '') + '</div>').join('');
    $('consultIssued').querySelectorAll('[data-consult-revoke]').forEach(btn => {
      btn.onclick = () => revokeConsult(btn.dataset.consultRevoke);
    });
  }
  if (!received.length) {
    $('consultReceived').innerHTML = '<div class="status">No referrals opened by this role yet.</div>';
  } else {
    $('consultReceived').innerHTML = received.map(g =>
      '<div class="consult-item"><div class="consult-item-head"><div><b>' + esc(g.patient_id) +
      '</b> ← from <b>' + esc(g.from_role) + '</b></div><div class="small muted">last opened ' +
      esc(fmtTime(g.last_redeemed_utc)) + '</div></div>' +
      '<div class="small muted">purpose: ' + esc(g.purpose) + ' · fields: ' + esc((g.fields || []).join(', ')) +
      ' · ' + esc(g.redeem_count || 0) + ' open(s)</div></div>').join('');
  }
}

async function loadConsults() {
  if (!activeRole) {
    $('consultIssued').innerHTML = '<div class="status">Sign in or choose a role first.</div>';
    $('consultReceived').innerHTML = '<div class="status">Sign in or choose a role first.</div>';
    $('consultIssuedCount').textContent = '0';
    $('consultReceivedCount').textContent = '0';
    return;
  }
  populateConsultTargets();
  try {
    const d = await api('/consults?role=' + encodeURIComponent(activeRole));
    lastConsults = d;
    renderConsultLists(d);
  } catch (e) {
    $('consultIssued').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
    $('consultReceived').innerHTML = '';
  }
}

async function createConsult() {
  if (!ensureRole()) return;
  const pid = $('consultPatient').value;
  const toRole = $('consultToRole').value;
  const purpose = $('consultPurpose').value.trim();
  const fields = Array.from(document.querySelectorAll('#consultFields input[type=checkbox]:checked')).map(x => x.value);
  if (!pid) { $('consultMsg').textContent = 'choose a patient in your scope'; return; }
  if (!toRole) { $('consultMsg').textContent = 'choose a target care team'; return; }
  if (!fields.length) { $('consultMsg').textContent = 'select at least one field'; return; }
  if (purpose.length < 3) { $('consultMsg').textContent = 'enter a purpose (at least 3 characters)'; return; }
  const btn = $('consultCreate');
  btn.disabled = true;
  $('consultMsg').textContent = 'creating scoped referral…';
  try {
    const g = await api('/consults', {method: 'POST', body: JSON.stringify({
      role: activeRole, patient_id: pid, to_role: toRole, fields: fields, purpose: purpose,
      ttl_minutes: parseInt($('consultTtl').value, 10) || 30,
      include_excerpts: $('consultExcerpts').checked
    })});
    $('consultCreated').classList.remove('hidden');
    $('consultCreated').innerHTML =
      '<div class="created-head"><span class="badge green">referral active</span><b>' + esc(g.patient_id) +
      '</b> → <b>' + esc(g.to_role) + '</b></div>' +
      '<div class="small muted">Share this code only with ' + esc(g.to_role) + '. It is shown only once and can be opened by that role until it expires or is revoked (' +
      esc(fmtTime(g.expires_utc)) + '); each open is audited · fields: ' + esc((g.fields || []).join(', ')) + '</div>' +
      '<div class="consult-code-row"><code class="consult-code">' + esc(g.code) + '</code>' +
      '<button class="btn secondary tiny" id="consultCopyCode">Copy code</button></div>' +
      '<div class="small muted">Purpose: ' + esc(g.purpose) + ' · ' + esc(g.bundle_stats.n_citations) +
      ' citation(s)' + (g.bundle_stats.n_excerpts ? ' · ' + esc(g.bundle_stats.n_excerpts) + ' excerpt(s)' : ' · no excerpts') +
      ' · stored grant holds no chart copy and only a hash of this code.</div>';
    $('consultCopyCode').onclick = () => copyText(g.code, $('consultCopyCode'), 'Copied');
    $('consultPurpose').value = '';
    $('consultMsg').textContent = 'referral created';
    await loadConsults();
    loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    $('consultMsg').innerHTML = '<span style="color:var(--red)">' + esc(e.message || e) + '</span>';
  }
  btn.disabled = false;
}

function renderConsultBundle(b, g) {
  const fields = b.fields || {};
  const fieldHtml = Object.keys(fields).map(f => {
    const entries = fields[f] || [];
    const body = entries.length
      ? entries.map(e => '<div class="val-row"><span class="val">' + esc(e.value) + '</span> <span class="cite">' +
          esc(e.chunk_id || '') + '</span></div>').join('')
      : '<div class="muted">Not found in the issuing team\'s authorized records.</div>';
    return '<div class="bundle-field"><h4>' + esc(FIELD_LABELS[f] || f) + '</h4>' + body + '</div>';
  }).join('');
  const excerpts = (b.excerpts || []).length
    ? '<div class="bundle-excerpts"><h3 style="font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted);margin:0">Supporting de-identified excerpts</h3>' +
      b.excerpts.map(x => '<div class="bundle-excerpt"><span class="cite">' + esc(x.chunk_id || '') +
        '</span><pre>' + esc(x.text || '') + '</pre></div>').join('') + '</div>'
    : '';
  $('consultBundle').innerHTML =
    '<div class="bundle-banner"><span class="bundle-title">Patient ' + esc(b.patient_id) + ' · ' + esc(b.source_role) +
    ' → ' + esc(activeRole) + '</span><span class="bundle-readonly">read-only consult view</span></div>' +
    '<div class="bundle-purpose"><b>Purpose:</b> ' + esc(g.purpose) + ' · <b>Expires:</b> ' + esc(fmtTime(g.expires_utc)) +
    ' · opened ' + esc(g.redeem_count || 0) + '× · rebuilt from current source records ' + esc(fmtTime(b.generated_utc)) + '</div>' +
    '<div class="field-grid">' + fieldHtml + '</div>' + excerpts +
    '<div class="small muted" style="margin-top:9px">Only the fields selected by the issuing team are shown. The target role does not gain general access to this patient\'s chart.</div>';
}

async function redeemConsult() {
  if (!ensureRole()) return;
  const code = $('consultCode').value.trim();
  if (!code) { $('consultRedeemMsg').textContent = 'paste a referral code first'; return; }
  const btn = $('consultRedeem');
  btn.disabled = true;
  $('consultRedeemMsg').textContent = 'opening referral…';
  $('consultBundle').classList.add('hidden');
  try {
    const d = await api('/consults/redeem', {method: 'POST', body: JSON.stringify({role: activeRole, code: code})});
    $('consultRedeemMsg').innerHTML = '<b style="color:var(--green)">Opened</b> · ' + esc(d.consult.from_role) +
      ' → ' + esc(activeRole) + ' · expires ' + esc(fmtTime(d.consult.expires_utc));
    renderConsultBundle(d.bundle, d.consult);
    $('consultBundle').classList.remove('hidden');
    $('consultCode').value = '';
    await loadConsults();
    loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    $('consultRedeemMsg').innerHTML = '<span style="color:var(--red)">' + esc(e.message || e) + '</span>';
  }
  btn.disabled = false;
}

async function revokeConsult(consultId) {
  if (!consultId || !activeRole) return;
  if (!confirm('Revoke this referral? The receiving team will no longer be able to open it.')) return;
  try {
    await api('/consults/' + encodeURIComponent(consultId) + '/revoke', {method: 'POST', body: JSON.stringify({role: activeRole})});
    await loadConsults();
    loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    $('consultMsg').innerHTML = '<span style="color:var(--red)">' + esc(e.message || e) + '</span>';
  }
}

function renderAuditSpark(records) {
  const box = $('auditSpark');
  if (!box) return;
  const rows = (records || []).slice(-24);
  if (!rows.length) { box.innerHTML = ''; return; }
  const width = 240, height = 42, gap = 2;
  const bw = Math.max(3, Math.floor((width - gap * (rows.length - 1)) / rows.length));
  const latOf = r => (r.latency_ms && (r.latency_ms.total || r.latency_ms.agent || 0)) || 0;
  const maxLat = Math.max(1, ...rows.map(latOf));
  const bars = rows.map((r, i) => {
    const lat = latOf(r);
    const h = r.refused ? Math.max(8, Math.round(10 + 26 * (lat / maxLat))) : Math.max(3, Math.round(4 + 30 * (lat / maxLat)));
    const color = r.refused ? '#d92d20' : (r.action === 'ingest' ? '#7c3aed' : (r.action === 'retract' ? '#e08a00' : (r.action === 'handoff' ? '#0e9f6e' : (r.action === 'cohort' || r.action === 'consult_create' ? '#0e7c86' : (r.action === 'consult_redeem' ? '#7c3aed' : (r.action === 'consult_revoke' ? '#e08a00' : '#3b82f6'))))));
    const y = height - h;
    const tip = esc((r.action || r.endpoint || 'query') + (r.refused ? ' refused' : '') + ' · ' + lat + ' ms');
    return '<rect x="' + (i * (bw + gap)) + '" y="' + y + '" width="' + bw + '" height="' + h + '" rx="1.5" fill="' + color + '"><title>' + tip + '</title></rect>';
  }).join('');
  box.innerHTML = '<div class="spark-head">last ' + rows.length + ' requests · bar height = latency</div>' +
    '<svg class="spark-svg" viewBox="0 0 ' + width + ' ' + height + '" preserveAspectRatio="none" role="img" aria-label="Recent request latency">' + bars + '</svg>' +
    '<div class="spark-legend"><span><i class="spark-dot" style="background:#3b82f6"></i>query</span>' +
    '<span><i class="spark-dot" style="background:#0e7c86"></i>cohort / consult</span>' +
    '<span><i class="spark-dot" style="background:#d92d20"></i>refused</span>' +
    '<span><i class="spark-dot" style="background:#7c3aed"></i>ingest</span></div>';
}

async function loadAuditMonitor() {
  const box = $('auditMonitor');
  if (!box) return;
  if (authRequired && !authKey) {
    box.innerHTML = '<div class="monitor-empty">Sign in with an access key to view access and privacy insights.</div>';
    return;
  }
  try {
    const d = await api('/audit/insights');
    lastAuditInsights = d;
    renderAuditMonitor(d);
  } catch (e) {
    box.innerHTML = '<div class="banner red">Access monitor unavailable: ' + esc(e.message || e) + '</div>';
  }
}

function renderAuditMonitor(d) {
  const box = $('auditMonitor');
  if (!box) return;
  const cons = d.consults || {};
  const changes = d.record_changes || {};
  const pct = Math.round((d.refusal_rate || 0) * 100);
  const stat = (label, value, cls) => '<div class="stat-card"><div class="label">' + esc(label) +
    '</div><div class="value' + (cls ? ' ' + cls : '') + '">' + esc(value) + '</div></div>';
  let html = '<div class="monitor-stats">' +
    stat('audit records', d.n_records) +
    stat('refused', d.n_refused, d.n_refused ? 'bad' : 'ok') +
    stat('refusal rate', pct + '%', (d.refusal_rate || 0) >= 0.25 ? 'bad' : '') +
    stat('scope-related refusals', d.n_out_of_scope, d.n_out_of_scope ? 'bad' : 'ok') +
    stat('consults opened', cons.opened || 0) +
    stat('ingest / retract', (changes.ingested || 0) + ' / ' + (changes.retracted || 0)) +
    stat('consent holds active', (d.consent_events && d.consent_events.active) || 0) +
    stat('FHIR exports', d.fhir_exports || 0) +
    stat('FHIR imports', d.fhir_imports || 0) +
    '</div>';

  const roles = d.by_role || [];
  const maxRole = Math.max(1, ...roles.map(r => r.n));
  const roleRows = roles.map(r => {
    const allow = Math.max(0, r.n - r.refused);
    const allowPct = (allow / maxRole) * 100;
    const denyPct = (r.refused / maxRole) * 100;
    return '<div class="mon-role-row"><span title="' + esc(r.role) + '">' + esc(r.role) + '</span>' +
      '<div class="mon-track" title="allowed ' + allow + ' · refused ' + r.refused + '">' +
      '<div class="mon-allow" style="width:' + allowPct + '%"></div>' +
      (r.refused ? '<div class="mon-deny" style="width:' + denyPct + '%"></div>' : '') +
      '</div><span class="mon-count">' + r.refused + ' / ' + r.n + '</span></div>';
  }).join('') || '<div class="monitor-empty">No role activity yet.</div>';

  const endpoints = (d.by_endpoint || []).slice(0, 8);
  const maxEp = Math.max(1, ...endpoints.map(e => e.n));
  const epRows = endpoints.map(e => '<div class="viz-bar-row" style="cursor:default">' +
    '<span class="viz-bar-label" title="' + esc(e.endpoint) + '">' + esc(e.endpoint) + '</span>' +
    '<div class="viz-bar-track"><div class="viz-bar-fill" style="width:' +
    Math.max(3, Math.round(e.n / maxEp * 100)) + '%"></div></div>' +
    '<span class="viz-bar-num">' + e.n + '</span></div>').join('') ||
    '<div class="monitor-empty">No endpoint activity yet.</div>';

  const flags = (d.flags || []).map(f => '<div class="mon-flag ' + esc(f.level || 'info') + '"><b>' +
    esc(f.title || '') + '</b>' + esc(f.detail || '') + '</div>').join('') ||
    '<div class="monitor-empty">No review signals.</div>';
  const reasons = (d.refusal_reasons || []).map(r =>
    '<span class="viz-pill">' + esc(r.reason) + ' · ' + r.count + '</span>').join('');

  const denied = (d.recent_refusals || []).slice().reverse().map(r => {
    const ts = String(r.ts || '').replace('T', ' ').replace('+00:00', ' UTC');
    return '<div class="mon-denied-row"><span class="muted">' + esc(ts) + '</span>' +
      '<span><span class="badge">' + esc(r.role || '?') + '</span></span>' +
      '<span class="kv">' + esc(r.endpoint || '') + '</span>' +
      '<span class="mon-reason">' + esc(r.refusal_reason || '') + '</span></div>';
  }).join('') || '<div class="small muted" style="margin-top:6px">No refused attempts recorded.</div>';

  html += '<div class="monitor-grid">' +
    '<div class="monitor-card"><h4>Role activity · refused / total</h4>' + roleRows + '</div>' +
    '<div class="monitor-card"><h4>Endpoint volume</h4>' + epRows + '</div>' +
    '<div class="monitor-card"><h4>Review signals</h4><div class="mon-flags">' + flags + '</div>' +
    (reasons ? '<div class="viz-summary" style="margin-top:9px">' + reasons + '</div>' : '') + '</div>' +
    '</div>';
  html += '<div class="mon-denied"><div class="audit-head"><h4 style="margin:0;font-size:11px;' +
    'text-transform:uppercase;letter-spacing:.65px;color:var(--muted)">Recent denied attempts</h4>' +
    (d.n_refused ? '<button class="btn tiny secondary" id="monitorShowRefused">Filter audit trail to refused</button>' : '') +
    '</div>' + denied + '</div>';
  box.innerHTML = html;
  if ($('monitorShowRefused')) $('monitorShowRefused').onclick = () => {
    $('auditState').value = 'true';
    loadAuditConsole();
    if ($('auditTable') && $('auditTable').scrollIntoView) $('auditTable').scrollIntoView({behavior: 'smooth', block: 'start'});
  };
}

async function loadConsents() {
  if (!canManageConsents()) return;
  const box = $('consentList');
  if (!box) return;
  try {
    const d = await api('/consents');
    renderConsents(d);
  } catch (e) {
    box.innerHTML = '<div class="banner red">Consent registry unavailable: ' + esc(e.message || e) + '</div>';
  }
}

function renderConsents(d) {
  const holds = d.holds || [];
  const expired = d.expired || [];
  const scheduled = holds.filter(h => h.expires_utc).length;
  const msg = $('consentMsg');
  if (msg) msg.textContent = holds.length + ' active hold(s)' +
    (scheduled ? ' · ' + scheduled + ' timed' : '') +
    (expired.length ? ' · ' + expired.length + ' auto-expired' : '') +
    (d.persistent ? ' · persistent registry' : ' · in-memory registry');
  const box = $('consentList');
  if (!box) return;
  let html = '';
  if (!holds.length) {
    html += '<div class="status">No active AI-processing holds. All patients in every team scope are available to AI paths.</div>';
  } else {
    html += holds.map(h =>
      '<div class="consult-item"><div class="consult-item-head"><div><b>' + esc(h.patient_id) +
      '</b> <span class="badge amber">AI hold</span>' +
      (h.expires_utc ? ' <span class="badge">auto-expires ' + esc(fmtTime(h.expires_utc)) + '</span>' : '') +
      '</div><div class="small muted">placed ' +
      esc(fmtTime(h.placed_utc)) + ' by ' + esc(h.placed_by || 'operator') + '</div></div>' +
      '<div class="consent-reason">reason: ' + esc(h.reason || '') + '</div>' +
      (h.ttl_minutes ? '<div class="consent-reason">ttl: ' + esc(h.ttl_minutes) + ' minute(s) · auto-release at expiry</div>' : '') +
      '<div class="actions"><button class="btn secondary tiny" data-consent-release="' + esc(h.patient_id) +
      '">Release hold</button></div></div>').join('');
  }
  if (expired.length) {
    html += '<div class="small muted" style="margin:8px 0 4px">Recently auto-expired holds</div>' +
      expired.slice(-5).reverse().map(h =>
        '<div class="consult-item"><div class="consult-item-head"><div><b>' + esc(h.patient_id) +
        '</b> <span class="badge">auto-expired</span></div><div class="small muted">held ' +
        esc(fmtTime(h.placed_utc)) + ' → expired ' + esc(fmtTime(h.expired_utc || h.expires_utc)) +
        '</div></div></div>').join('');
  }
  box.innerHTML = html;
  box.querySelectorAll('[data-consent-release]').forEach(btn => {
    btn.onclick = () => releaseConsent(btn.dataset.consentRelease);
  });
}

async function holdConsent() {
  if (!canManageConsents()) return;
  const pid = ($('consentPatient').value || '').trim();
  const reason = ($('consentReason').value || '').trim();
  if (!pid) { $('consentMsg').textContent = 'enter a patient id'; return; }
  if (reason.length < 3) { $('consentMsg').textContent = 'enter a reason (at least 3 characters)'; return; }
  const btn = $('consentHold');
  const ttlRaw = ($('consentTtl') ? $('consentTtl').value : '').trim();
  const payload = {patient_id: pid, reason: reason};
  if (ttlRaw) payload.ttl_minutes = parseInt(ttlRaw, 10);
  btn.disabled = true;
  try {
    await api('/consents/hold', {method: 'POST', body: JSON.stringify(payload)});
    $('consentPatient').value = '';
    $('consentReason').value = '';
    if ($('consentTtl')) $('consentTtl').value = '';
    await loadConsents();
    $('consentMsg').textContent = 'AI-processing hold placed for ' + pid +
      (ttlRaw ? ' · auto-expires in ' + ttlRaw + ' min' : '') + ' · audited';
    loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
    if (activeRole) loadPatients();
  } catch (e) {
    $('consentMsg').innerHTML = '<span style="color:var(--red)">' + esc(e.message || e) + '</span>';
  }
  btn.disabled = false;
}

async function releaseConsent(pid) {
  if (!canManageConsents() || !pid) return;
  if (!confirm('Release the AI-processing hold for ' + pid + '? Retrieval and exports for this patient will be available again.')) return;
  try {
    await api('/consents/release', {method: 'POST', body: JSON.stringify({patient_id: pid, reason: 'released from operator console'})});
    await loadConsents();
    $('consentMsg').textContent = 'AI-processing hold released for ' + pid + ' · audited';
    loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
    if (activeRole) loadPatients();
  } catch (e) {
    $('consentMsg').innerHTML = '<span style="color:var(--red)">' + esc(e.message || e) + '</span>';
  }
}

async function loadLedger() {
  if (!canManageConsents()) return;
  const pid = ($('ledgerPatient').value || '').trim();
  const out = $('ledgerOut');
  if (!pid) { $('ledgerMsg').textContent = 'enter a patient id'; return; }
  $('ledgerMsg').textContent = 'building ledger…';
  try {
    const d = await api('/patients/' + encodeURIComponent(pid) + '/access-ledger');
    renderLedger(d);
    $('ledgerMsg').textContent = d.n_events + ' event(s) · ledger access audited';
    loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    $('ledgerOut').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
    $('ledgerMsg').textContent = '';
  }
}

function renderLedger(d) {
  const out = $('ledgerOut');
  if (!out) return;
  const hold = d.active_hold;
  let html = '<div class="small muted">Owner team <b>' + esc(d.owner_role) + '</b> · generated ' +
    esc(fmtTime(d.generated_utc)) + '</div>';
  if (hold) {
    html += '<div class="ledger-hold"><b>Active AI-processing hold</b> · placed ' +
      esc(fmtTime(hold.placed_utc)) + ' by ' + esc(hold.placed_by || 'operator') +
      (hold.expires_utc ? ' · auto-expires ' + esc(fmtTime(hold.expires_utc)) : '') +
      '<br>Reason: ' + esc(hold.reason || '') + '</div>';
  } else {
    html += '<div class="status" style="margin:8px 0">No active AI-processing hold for this patient.</div>';
  }
  const roles = (d.by_role || []).map(r => '<span class="viz-pill">' + esc(r.role) + ' · ' + r.n + '</span>').join('');
  const actions = (d.by_action || []).map(a => '<span class="viz-pill">' + esc(a.action) + ' · ' + a.n + '</span>').join('');
  html += '<div class="viz-summary">' + roles + actions + '</div>';
  const rows = d.records || [];
  if (!rows.length) {
    html += '<div class="monitor-empty">No audited events touch this patient yet.</div>';
  } else {
    html += '<div style="margin-top:8px">' + rows.slice().reverse().map(r => {
      const ts = r.ts ? String(r.ts).replace('T', ' ').replace('+00:00', ' UTC') : '';
      let detail = '';
      if (r.action === 'fhir_export' && r.fhir) detail = ' · ' + esc(r.fhir.n_resources) + ' FHIR resources';
      else if (r.action === 'consult_create' || r.action === 'consult_redeem' || r.action === 'consult_revoke') {
        const c = r.consult || {};
        detail = ' · ' + esc(c.from_role || '') + ' → ' + esc(c.to_role || '') +
          (c.purpose ? ' · ' + esc(c.purpose.slice(0, 50)) : '');
      } else if (r.consent && r.consent.reason) detail = ' · ' + esc(r.consent.reason.slice(0, 70));
      else if (r.question) detail = ' · ' + esc(r.question.slice(0, 80));
      const outcome = r.refused ? ' <span class="badge red">refused</span>'
        : ' <span class="badge green">' + esc(r.action || 'ok') + '</span>';
      return '<div class="ledger-event"><b>' + esc(r.role || '?') + '</b> · <code>' + esc(r.endpoint || '') +
        '</code>' + outcome + ' <span class="muted">' + esc(ts) + '</span>' + detail +
        (r.refusal_reason ? ' · <span style="color:var(--red)">' + esc(r.refusal_reason) + '</span>' : '') + '</div>';
    }).join('') + '</div>';
  }
  out.innerHTML = html;
}

async function downloadAuditReport() {
  const msg = $('auditMonitorMsg');
  if (msg) msg.textContent = 'building report…';
  try {
    const d = lastAuditInsights || await api('/audit/insights');
    let v = null;
    try { v = await api('/audit/verify'); } catch (e) { v = null; }
    const cons = d.consults || {};
    const changes = d.record_changes || {};
    const cevents = d.consent_events || {};
    const lines = [
      '# MedVault audit & access report',
      '',
      '- Generated (UTC): ' + (d.generated_utc || new Date().toISOString()),
      '- Filter: ' + (d.filter_role || 'all roles'),
      '- Audit chain verification: ' + (v ? (v.ok ? 'OK' : 'FAILED (' + (v.violations || []).length + ' violations)')
        : 'not available for role-scoped key (operator key required)'),
      '- Records: ' + ((v && v.n != null) ? v.n : d.n_records) + ' · head hash: ' + (v && v.head_hash ? '`' + v.head_hash + '`' : 'operator only'),
      '- Requests refused: ' + d.n_refused + ' / ' + d.n_records + ' (' + Math.round((d.refusal_rate || 0) * 100) + '%)',
      '- Scope-related refusals: ' + d.n_out_of_scope,
      '- Consults: created ' + (cons.created || 0) + ' · opened ' + (cons.opened || 0) +
        ' · revoked ' + (cons.revoked || 0) + ' · refused ' + (cons.refused || 0),
      '- Record changes: ingested ' + (changes.ingested || 0) + ' · retracted ' + (changes.retracted || 0),
      '- Consent holds: active ' + (cevents.active || 0) + ' · placed ' + (cevents.held || 0) +
        ' · released ' + (cevents.released || 0) + ' · auto-expired ' + (cevents.expired || 0),
      '- FHIR R4 exports: ' + (d.fhir_exports || 0) + ' · imports: ' + (d.fhir_imports || 0),
      '',
      '## Role activity',
      ...((d.by_role || []).length ? d.by_role.map(r => '- ' + r.role + ': ' + r.refused + ' refused / ' +
        r.n + ' total (' + Math.round((r.refusal_rate || 0) * 100) + '%)') : ['- none']),
      '',
      '## Endpoint volume',
      ...((d.by_endpoint || []).length ? d.by_endpoint.map(e => '- ' + e.endpoint + ': ' + e.n +
        ' (' + e.refused + ' refused)') : ['- none']),
      '',
      '## Refusal reasons',
      ...((d.refusal_reasons || []).length ? d.refusal_reasons.map(r => '- ' + r.reason + ': ' + r.count) : ['- none']),
      '',
      '## Review signals',
      ...((d.flags || []).length ? d.flags.map(f => '- [' + (f.level || 'info') + '] ' + f.title + ' — ' + f.detail) : ['- none']),
      '',
      '## Recent denied attempts',
      ...((d.recent_refusals || []).length ? d.recent_refusals.slice().reverse().map(r =>
        '- ' + (r.ts || '') + ' · ' + (r.role || '?') + ' · ' + (r.endpoint || '') + ' · ' + (r.refusal_reason || '')) : ['- none']),
      '',
      'Generated locally by MedVault from the hash-chained audit log; metadata only, no question text or answers.'
    ];
    downloadBlob(lines.join('\n') + '\n', 'medvault_audit_report.md', 'text/markdown');
    if (msg) msg.textContent = 'audit report downloaded';
  } catch (e) {
    if (msg) msg.textContent = 'report failed: ' + (e.message || e);
  }
}

async function loadPrivacy() {
  if (authRequired && !authKey) {
    $('privstatus').textContent = 'sign in to view privacy status';
    if ($('privCards')) $('privCards').innerHTML = '<div class="status" style="grid-column:1/-1;padding:12px">Sign in with an access key to view the privacy and audit summary.</div>';
    if ($('accessControl')) $('accessControl').textContent = 'Sign in with an access key to view roles and access-key bindings.';
    return;
  }
  try {
    const s = await api('/privacy/status');
    renderPrivacy(s);
    if (canManageConsents()) loadConsents();
  } catch (e) {
    $('privstatus').textContent = 'privacy status unavailable';
  }
}

function renderPrivacy(s) {
  const scan = s.index_pii_scan || {};
  const audit = s.audit || {};
  $('privstatus').innerHTML =
    'index: <b>' + esc(s.n_chunks) + '</b> chunks · redacted at ingest: <b>' + (s.pii_redacted_at_ingest ? 'yes' : 'no') + '</b>' +
    '<br>PII scan: <b>' + (scan.total_hits === 0 ? '0 residual hits' : esc(scan.total_hits) + ' hits') + '</b>' +
    (scan.n_texts ? ' over ' + esc(scan.n_texts) + ' texts' : '') +
    '<br>live ingested chunks: <b>' + esc(s.ingested_chunks || 0) + '</b>' +
    '<br>consult grants: <b>' + esc((s.consults || {}).active || 0) + '</b> active · <b>' + esc((s.consults || {}).opened || 0) + '</b> opened' +
    '<br>consent holds: <b>' + esc((s.consent_holds || {}).active || 0) + '</b> active in view' +
    ((s.consent_holds || {}).scheduled ? ' · <b>' + esc((s.consent_holds || {}).scheduled) + '</b> timed' : '') +
    ((s.consent_holds || {}).expired ? ' · <b>' + esc((s.consent_holds || {}).expired) + '</b> auto-expired' : '') +
    '<br>audit: <b>' + esc(audit.n || 0) + '</b> records · chain ' +
    (audit.ok ? '<b style="color:var(--green)">ok</b>' : '<b style="color:var(--red)">' + esc(audit.violations) + ' violations</b>');

  const cards = $('privCards');
  if (cards) {
    const stat = (label, value, cls) => '<div class="stat-card"><div class="label">' + esc(label) +
      '</div><div class="value' + (cls ? ' ' + cls : '') + '">' + esc(value) + '</div></div>';
    const ops = s.operations || {};
    const opsScoped = ops.scope === 'operator-only';
    const agentLat = (ops.latency_ms && ops.latency_ms['/agent']) || {};
    cards.innerHTML =
      stat('chunks indexed', s.n_chunks) +
      stat('redacted at ingest', s.pii_redacted_at_ingest ? 'yes' : 'no', s.pii_redacted_at_ingest ? 'ok' : 'bad') +
      stat('residual PII hits', scan.total_hits === 0 ? '0' : String(scan.total_hits), scan.total_hits === 0 ? 'ok' : 'bad') +
      stat('roles', s.roles) +
      stat('audit records', audit.n || 0) +
      stat('audit chain', audit.ok ? 'ok' : (audit.violations + ' violations'), audit.ok ? 'ok' : 'bad') +
      stat('refused requests', audit.refused || 0) +
      stat('live ingested chunks', s.ingested_chunks || 0) +
      stat('consult grants active', (s.consults || {}).active || 0) +
      stat('consult grants opened', (s.consults || {}).opened || 0) +
      stat('consent holds active', (s.consent_holds || {}).active || 0, ((s.consent_holds || {}).active || 0) ? 'bad' : 'ok') +
      stat('requests served', opsScoped ? 'operator only' : (ops.requests_total || 0)) +
      stat('P95 /agent latency', opsScoped ? 'operator only' : ((agentLat.p95 || 0) + ' ms'));
  }

  const ac = s.access_control || {mode: 'role_header', bound_roles: []};
  const roles = (ac.bound_roles || []).map(r => r.role);
  populateAuditRoles(roles);
  const box = $('accessControl');
  if (box) {
    const modeLabel = ac.mode === 'role_keys'
      ? 'Role access keys (key → role bound server-side)'
      : (ac.mode === 'operator_keys'
        ? 'Operator access key (global audit view)'
        : 'Local demo selector (role header)');
    const accessCell = (r) => ac.mode === 'role_keys' ? (esc(r.keys) + ' bound key(s)')
      : (ac.mode === 'operator_keys' ? 'operator key (global)' : 'role selector');
    let html = '<div style="margin-bottom:6px">' + (ac.scope === 'role' ? 'Role-scoped view · ' : '') +
      'Mode: <b>' + esc(modeLabel) + '</b>' +
      (ac.operator_keys ? ' · ' + esc(ac.operator_keys) + ' operator key(s)' : '') +
      '<br>Active role: <b>' + esc(activeRole || '—') + '</b>' +
      (activeRole ? ' · ' + esc((patientsInScope || []).length) + ' patients in scope' : '') + '</div>';
    html += '<table><thead><tr><th>Role</th><th>Scope</th><th>Access keys</th></tr></thead><tbody>' +
      (ac.bound_roles || []).map(r => '<tr><td>' + esc(r.role) + '</td><td>' + esc(r.scope_size) +
        ' patients' + (r.scope_size_total && r.scope_size_total !== r.scope_size ? ' (' + esc(r.scope_size_total - r.scope_size) + ' on hold)' : '') +
        '</td><td>' + accessCell(r) + '</td></tr>').join('') +
      '</tbody></table><div class="small muted" style="margin-top:6px">Raw access keys are never returned by the API.</div>';
    box.innerHTML = html;
  }
  const opsBox = $('opsPanel');
  if (opsBox) {
    const ops = s.operations || {};
    const byEp = ops.by_endpoint || {};
    const entries = Object.keys(byEp).map(k => [k, byEp[k] || 0]).sort((a, b) => b[1] - a[1]).slice(0, 8);
    if (!entries.length) {
      opsBox.innerHTML = '<div class="status">No requests recorded since the service started.</div>';
    } else {
      const max = Math.max.apply(null, entries.map(e => e[1]).concat([1]));
      const lat = ops.latency_ms || {};
      opsBox.innerHTML = entries.map(e => {
        const p95 = lat[e[0]] && lat[e[0]].p95;
        return '<div class="ops-row" title="' + esc(e[0]) + '"><div class="small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(e[0]) + '</div>' +
          '<div class="ops-track"><div class="ops-fill" style="width:' + Math.max(3, Math.round(e[1] * 100 / max)) + '%"></div></div>' +
          '<div class="ops-lat">' + esc(e[1]) + ' req' + (p95 !== undefined ? ' · p95 ' + esc(p95) + ' ms' : '') + '</div></div>';
      }).join('') + '<div class="small muted">Kinds: ' + esc(JSON.stringify(ops.by_kind || {})) + '</div>';
    }
  }
}

async function loadAuditRecent() {
  if (authRequired && !authKey) { $('auditRecent').innerHTML = '<div class="status">Sign in to view recent activity.</div>'; $('auditSpark').innerHTML = ''; return; }
  try {
    const d = await api('/audit/recent?limit=6');
    renderAuditSpark(d.records || []);
    if (!d.records || !d.records.length) { $('auditRecent').innerHTML = '<div class="status">No audit records yet.</div>'; return; }
    $('auditRecent').innerHTML = d.records.slice().reverse().map(r => {
      const flt = r.filters || {};
      const fltTxt = ['diagnosis', 'drug', 'side'].map(k => flt[k] ? k + '=' + flt[k] : '').filter(Boolean).join(' ');
      const cons = r.consult || {};
      let what = r.question_redacted ? '<span class="muted">query · question hidden (role-scoped view)</span>'
        : (esc((r.question || '').slice(0, 70)) + ((r.question || '').length > 70 ? '…' : ''));
      if (r.action === 'ingest') what = 'ingest ' + esc(r.doc_id || '');
      else if (r.action === 'retract') what = 'retract ' + esc(r.doc_id || '') + ' for ' + esc(r.patient_id || '');
      else if (r.action === 'handoff') what = 'handoff ' + esc(r.patient_id || '');
      else if (r.action === 'cohort') what = 'cohort ' + esc(fltTxt || 'all authorized') + ' → ' + esc(r.n_matched ?? 0) + ' matched';
      else if (r.action === 'consult_create') what = 'referral ' + esc(cons.patient_id || r.patient_id || '') + ' → ' + esc(cons.to_role || '') + ' · ' + esc((cons.purpose || '').slice(0, 60));
      else if (r.action === 'consult_redeem') what = 'opened referral ' + esc(cons.patient_id || r.patient_id || '') + ' from ' + esc(cons.from_role || '');
      else if (r.action === 'consult_revoke') what = 'revoked referral ' + esc(cons.patient_id || r.patient_id || '') + ' → ' + esc(cons.to_role || '');
      else if (r.action === 'fhir_export') what = 'FHIR R4 export ' + esc(r.patient_id || '') + ((r.fhir && r.fhir.n_resources) ? ' · ' + esc(r.fhir.n_resources) + ' resources' : '');
      else if (r.action === 'fhir_ingest') what = 'FHIR R4 import ' + esc(r.patient_id || '') + ((r.fhir_import && r.fhir_import.n_fields) ? ' · ' + esc(r.fhir_import.n_fields) + ' field(s)' : '');
      else if (r.action === 'consent_hold') what = 'AI hold placed on ' + esc(r.patient_id || '') + ((r.consent && r.consent.reason) ? ' · ' + esc(r.consent.reason.slice(0, 60)) : '');
      else if (r.action === 'consent_release') what = 'AI hold released for ' + esc(r.patient_id || '');
      else if (r.action === 'consent_expire') what = 'AI hold auto-expired for ' + esc(r.patient_id || '');
      else if (r.action === 'access_ledger') what = 'access ledger opened for ' + esc(r.patient_id || '');
      const stateMap = {ingest: 'indexed', retract: 'retracted', handoff: 'exported', cohort: 'searched',
        consult_create: 'referral created', consult_redeem: 'referral opened', consult_revoke: 'referral revoked',
        fhir_export: 'FHIR exported', fhir_ingest: 'FHIR imported', consent_hold: 'AI hold placed',
        consent_release: 'AI hold released', consent_expire: 'AI hold auto-expired',
        access_ledger: 'ledger opened'};
      const state = r.refused ? '<span style="color:var(--red)">refused</span>' : (stateMap[r.action] || 'ok');
      return '<div class="audit-item"><b>' + esc(r.role || '?') + '</b> · ' + esc(r.tool || r.endpoint || '') +
        ' · ' + state + '<br>' + what + '</div>';
    }).join('');
  } catch (e) { $('auditRecent').innerHTML = '<div class="status">Recent activity unavailable.</div>'; }
}

async function loadAuditConsole() {
  if (!$('auditTable')) return;
  loadAuditMonitor();
  if (authRequired && !authKey) { $('auditTable').innerHTML = '<div class="status">Sign in with an access key to view audit records.</div>'; return; }
  const params = new URLSearchParams();
  params.set('limit', ($('auditLimit') && $('auditLimit').value) || '50');
  if ($('auditRole') && $('auditRole').value) params.set('role', $('auditRole').value);
  if ($('auditState') && $('auditState').value !== '') params.set('refused', $('auditState').value);
  if ($('auditEndpoint') && $('auditEndpoint').value) params.set('endpoint', $('auditEndpoint').value);
  try {
    const d = await api('/audit/recent?' + params.toString());
    renderAuditConsole(d);
  } catch (e) {
    $('auditTable').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
  }
}

function renderAuditConsole(d) {
  $('auditSummary').innerHTML = 'Showing <b>' + (d.records || []).length + '</b> of <b>' +
    esc(d.n_matched ?? (d.records || []).length) + '</b> matched · <b>' + esc(d.n_total || 0) +
    '</b> records in the local hash-chained log';
  if (!d.records || !d.records.length) {
    $('auditTable').innerHTML = '<div class="status" style="padding:8px 0">No audit records match these filters.</div>';
    return;
  }
  $('auditTable').innerHTML = d.records.slice().reverse().map(r => {
    const outcomeMap = {
      ingest: '<span class="badge green">indexed</span>',
      retract: '<span class="badge amber">retracted</span>',
      handoff: '<span class="badge green">exported</span>',
      cohort: '<span class="badge green">searched</span>',
      consult_create: '<span class="badge green">referral created</span>',
      consult_redeem: '<span class="badge green">referral opened</span>',
      consult_revoke: '<span class="badge amber">referral revoked</span>',
      fhir_export: '<span class="badge green">FHIR exported</span>',
      fhir_ingest: '<span class="badge green">FHIR imported</span>',
      consent_hold: '<span class="badge amber">AI hold placed</span>',
      consent_release: '<span class="badge green">AI hold released</span>',
      consent_expire: '<span class="badge green">AI hold auto-expired</span>',
      access_ledger: '<span class="badge">ledger opened</span>'
    };
    const outcome = r.refused ? '<span class="badge red">refused</span>'
      : (outcomeMap[r.action] || '<span class="badge green">allowed</span>');
    const cons = r.consult || {};
    let what;
    if (r.action === 'ingest') what = 'ingested <b>' + esc(r.doc_id || '') + '</b> for patient <b>' + esc(r.patient_id || '') + '</b>';
    else if (r.action === 'retract') what = 'retracted <b>' + esc(r.doc_id || '') + '</b> for patient <b>' + esc(r.patient_id || '') + '</b>';
    else if (r.action === 'handoff') what = 'handoff summary for patient <b>' + esc(r.patient_id || '') + '</b>';
    else if (r.action === 'cohort') what = 'cohort search on authorized scope · <b>' + esc(r.n_matched ?? 0) + '</b> matched · filters: <code>' + esc(JSON.stringify(r.filters || {})) + '</code>';
    else if (r.action === 'consult_create') what = 'scoped referral for patient <b>' + esc(cons.patient_id || r.patient_id || '') + '</b> → <b>' + esc(cons.to_role || '') + '</b> · fields <code>' + esc((cons.fields || []).join(', ')) + '</code> · purpose: ' + esc(cons.purpose || '');
    else if (r.action === 'consult_redeem') what = 'opened referral for patient <b>' + esc(cons.patient_id || r.patient_id || '') + '</b> from <b>' + esc(cons.from_role || '') + '</b> · fields <code>' + esc((cons.fields || []).join(', ')) + '</code>';
    else if (r.action === 'consult_revoke') what = 'revoked referral for patient <b>' + esc(cons.patient_id || r.patient_id || '') + '</b> → <b>' + esc(cons.to_role || '') + '</b>';
    else if (r.action === 'fhir_export') what = 'de-identified FHIR R4 export for patient <b>' + esc(r.patient_id || '') + '</b> · <b>' +
      esc((r.fhir && r.fhir.n_resources) || 0) + '</b> resources · residual PII scan ' +
      ((r.fhir && r.fhir.residual_pii_ok) ? 'passed' : 'n/a');
    else if (r.action === 'fhir_ingest') what = 'FHIR R4 import for patient <b>' + esc(r.patient_id || '') + '</b> · mapped <b>' +
      esc((r.fhir_import && r.fhir_import.n_fields) || 0) + '</b> clinical field(s) · source entries <b>' +
      esc((r.fhir_import && r.fhir_import.n_entries) || 0) + '</b> · Patient identity skipped: ' +
      ((r.fhir_import && r.fhir_import.patient_identity_skipped) ? 'yes' : 'no');
    else if (r.action === 'consent_hold') what = 'AI-processing hold placed on patient <b>' + esc(r.patient_id || '') + '</b> · reason: ' + esc((r.consent || {}).reason || '') + ((r.consent && r.consent.expires_utc) ? ' · auto-expires ' + esc(fmtTime(r.consent.expires_utc)) : '');
    else if (r.action === 'consent_release') what = 'AI-processing hold released for patient <b>' + esc(r.patient_id || '') + '</b> · reason: ' + esc((r.consent || {}).release_reason || (r.consent || {}).reason || '');
    else if (r.action === 'consent_expire') what = 'timed AI-processing hold auto-expired for patient <b>' + esc(r.patient_id || '') + '</b> · returned to effective scope';
    else if (r.action === 'access_ledger') what = 'patient access ledger opened for <b>' + esc(r.patient_id || '') + '</b>';
    else what = r.question_redacted ? '<span class="muted">question hidden for role-scoped audit view</span>' : esc(r.question || '');
    const ts = r.ts ? String(r.ts).replace('T', ' ').replace('+00:00', ' UTC') : '';
    const tool = r.tool ? (' · <span class="muted">' + esc(r.tool) + '</span>') : '';
    return '<div class="audit-row"><div><span class="badge">' + esc(r.role || '?') + '</span> ' + outcome +
      ' <b>' + esc(r.endpoint || '') + '</b>' + tool + ' <span class="muted small">' + esc(ts) + '</span></div>' +
      '<div class="q">' + what + '</div>' +
      (r.refusal_reason ? '<div class="small" style="color:var(--red)">reason: ' + esc(r.refusal_reason) + '</div>' : '') +
      '<details><summary>details</summary>' +
      '<div class="kv">record ' + esc(r.id || '') + ' · scope_size ' + esc(r.scope_size ?? '?') +
      (r.n_retrieved ? ' · retrieved ' + esc(r.n_retrieved) : '') +
      (r.n_citations ? ' · citations ' + esc(r.n_citations) : '') +
      (r.context_patient ? ' · context_patient ' + esc(r.context_patient) : '') + '</div>' +
      '<div class="kv">latency_ms: ' + esc(JSON.stringify(r.latency_ms || {})) + '</div>' +
      '<div class="kv">guard: ' + esc(JSON.stringify(r.guard || {})) + '</div>' +
      (r.retrieved_ids && r.retrieved_ids.length ? '<div class="kv">retrieved: ' + esc(r.retrieved_ids.join(', ')) + '</div>' : '') +
      (r.citations && r.citations.length ? '<div class="kv">citations: ' + esc(r.citations.join(', ')) + '</div>' : '') +
      (r.consult ? '<div class="kv">consult: ' + esc(JSON.stringify(r.consult)) + '</div>' : '') +
      (r.consent ? '<div class="kv">consent: ' + esc(JSON.stringify(r.consent)) + '</div>' : '') +
      (r.fhir ? '<div class="kv">fhir: ' + esc(JSON.stringify(r.fhir)) + '</div>' : '') +
      '</details></div>';
  }).join('');
}

async function verifyAudit() {
  const targets = [$('auditVerifyOut2')].filter(Boolean);
  try {
    const v = await api('/audit/verify');
    const msg = v.ok ? ('OK · ' + v.n + ' records · 0 violations · chain ' + (v.chain_records || 0)) :
      ('violations: ' + v.violations.length + ' / ' + v.n + ' records');
    targets.forEach(t => { t.textContent = msg; t.style.color = v.ok ? 'var(--green)' : 'var(--red)'; });
    loadAuditRecent(); loadAuditConsole(); loadPrivacy();
  } catch (e) {
    targets.forEach(t => { t.textContent = 'verify failed: ' + (e.message || e); t.style.color = 'var(--red)'; });
  }
}

function renderLabModes() {
  const box = $('labModes');
  if (!box) return;
  const modes = (healthInfo && healthInfo.retrieval_modes) || ['dense', 'hybrid', 'bm25'];
  const list = modes.slice();
  if (healthInfo && healthInfo.rerank_available) list.push('rerank');
  const labels = {dense: 'dense', hybrid: 'hybrid (dense + BM25)', bm25: 'bm25 (lexical)', rerank: 'rerank (cross-encoder)'};
  box.innerHTML = list.map(m => '<label><input type="checkbox" value="' + esc(m) + '"' +
    (m === 'rerank' ? '' : ' checked') + '> ' + esc(labels[m] || m) + '</label>').join('') +
    (healthInfo && !healthInfo.rerank_available
      ? '<span class="small muted">cross-encoder rerank is benchmarked offline; its model is not cached on this offline host</span>' : '');
}

function labModesList() {
  return Array.from($('labModes').querySelectorAll('input[type=checkbox]:checked')).map(x => x.value);
}

async function runRetrievalCompare() {
  if (!activeRole) { alert('sign in or choose a role first'); return; }
  const q = ($('labQ').value || '').trim();
  if (!q) { alert('enter a question'); return; }
  const modes = labModesList();
  if (!modes.length) { alert('select at least one retrieval mode'); return; }
  const k = parseInt($('labK').value, 10) || 5;
  const pid = $('labPatient').value || null;
  const btn = $('labRun');
  btn.disabled = true;
  $('labOut').innerHTML = '<div class="status" style="padding:18px">Running ' + modes.length + ' retrieval configuration(s) inside the authorized scope…</div>';
  try {
    const rec = await api('/retrieval/compare', {method: 'POST', body: JSON.stringify({
      role: activeRole, question: q, k: k, patient_id: pid, modes: modes})});
    renderLabResults(rec);
  } catch (e) {
    $('labOut').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
  }
  btn.disabled = false;
  loadPrivacy(); loadAuditRecent();
  if (isViewActive('privacy')) loadAuditConsole();
}

function renderLabResults(rec) {
  if (!rec.results || rec.refused) {
    $('labOut').innerHTML = '<div class="banner red"><b>Refused before retrieval</b> · ' +
      esc(rec.refusal_reason || 'refused') + '<br>guard: <span class="kv">' + esc(JSON.stringify(rec.guard || {})) +
      '</span><br>No vector query was executed; 0 chunks were scored.</div>';
    return;
  }
  let html = '<div class="banner green"><b>Role ' + esc(rec.role) + '</b> · scope <b>' + esc(rec.scope_size) +
    '</b> authorized patients' + (rec.patient_id ? ' · restricted to <b>' + esc(rec.patient_id) + '</b>' : '') +
    ' · k=' + esc(rec.k) + ' · total ' + esc(rec.total_ms) + ' ms · <b>patient_id ∈ scope:</b> ' +
    (rec.all_in_scope ? 'verified for every returned hit' : 'CHECK FAILED') + '</div>';
  html += '<div class="lab-results">' + rec.results.map(r => renderLabColumn(r, rec)).join('') + '</div>';
  $('labOut').innerHTML = html;
}

function renderLabColumn(r, rec) {
  let h = '<div class="lab-col"><div class="lab-col-head"><div><b>' + esc(r.label || r.id) + '</b>' +
    '<div class="small" style="margin-top:3px">' +
    (r.error ? '<span class="badge red">error</span>' : '<span class="badge green">patient_id ∈ scope</span>') +
    '</div></div><div class="latency">' + esc(r.latency_ms) + ' ms</div></div>';
  if (r.error) return h + '<div class="banner red" style="margin-top:8px">' + esc(r.error) + '</div></div>';
  const info = r.info || {};
  h += '<div class="small muted" style="margin-top:6px">allowed patients ' + esc(info.allowed_patients ?? rec.scope_size) +
    ' · pool chunks ' + esc(info.pool_chunks ?? '—') + ' · top dense ' + esc(r.top_dense) + '</div>';
  if (!r.hits || !r.hits.length) return h + '<div class="muted" style="margin-top:8px">No hits returned.</div></div>';
  const hasRerank = r.hits.some(x => x.rerank != null);
  h += '<div class="table-wrap"><table><thead><tr><th>#</th><th>chunk_id</th><th>patient</th><th>dense</th><th>bm25</th><th>rrf</th>' +
    (hasRerank ? '<th>rerank</th>' : '') + '<th>excerpt</th></tr></thead><tbody>';
  r.hits.forEach(x => {
    h += '<tr><td>' + esc(x.rank) + '</td><td class="kv">' + esc(x.chunk_id) + '</td><td>' + esc(x.patient_id) +
      ' <span class="badge green">in scope</span></td><td>' + esc(x.dense) + '</td><td>' + esc(x.bm25) +
      '</td><td>' + esc(x.rrf) + '</td>' + (hasRerank ? '<td>' + esc(x.rerank) + '</td>' : '') +
      '<td class="excerpt">' + esc((x.text || '').slice(0, 170)) + '</td></tr>';
  });
  h += '</tbody></table></div></div>';
  return h;
}

function addUser(text) {
  $('welcome') && $('welcome').remove();
  const el = document.createElement('div'); el.className = 'msg user'; el.textContent = text; $('msgs').appendChild(el);
  $('msgs').scrollTop = $('msgs').scrollHeight;
}

function addSystemCard(rec) {
  $('welcome') && $('welcome').remove();
  const el = document.createElement('div'); el.className = 'msg assistant';
  el.innerHTML = '<div class="badges"><span class="badge green">record indexed</span>' +
    '<span class="badge">' + esc(rec.doc_id) + '</span><span class="badge">' + esc(rec.n_chunks) + ' chunk(s)</span>' +
    '<span class="badge green">PII scan: 0 hits</span></div>' +
    '<div class="answer">Patient <b>' + esc(rec.patient_id) + '</b> · de-identified at ingest and added to ChromaDB.<br>' +
    '<span class="kv">redactions: ' + esc(JSON.stringify(rec.redaction_counts || {})) + '</span></div>' +
    '<details><summary>Stored de-identified text</summary><pre style="white-space:pre-wrap;font-size:12px">' +
    esc(rec.preview || '') + '</pre></details>';
  $('msgs').appendChild(el);
  $('msgs').scrollTop = $('msgs').scrollHeight;
}

function addAssistant(rec) {
  const el = document.createElement('div'); el.className = 'msg assistant';
  const tool = (rec.agent && rec.agent.tool) || 'clinical_qa';
  let badges = '<span class="badge">' + esc(tool) + '</span>';
  if (rec.agent && rec.agent.context_patient) badges += '<span class="badge amber">follow-up · ' + esc(rec.agent.context_patient) + '</span>';
  if (rec.refused) badges += '<span class="badge red">refused · ' + esc(rec.refusal_reason || '') + '</span>';
  else badges += '<span class="badge green">answered</span>';
  if (rec.citations && rec.citations.length) badges += '<span class="badge">' + rec.citations.length + ' citation(s)</span>';
  if (rec.citation_fallback) badges += '<span class="badge amber">citation fallback · ' + esc(rec.citation_fallback) + '</span>';
  if (rec.numeric_fallback) badges += '<span class="badge amber">numeric fallback · unverified number withheld</span>';
  if (rec.assertion_fallback) badges += '<span class="badge amber">assertion fallback · unverified clinical claim withheld</span>';
  if (rec.structured_recovery) badges += '<span class="badge green">structured recovery · record value shown</span>';
  const gd = rec.guard || {};
  if (gd.unsupported_numbers && gd.unsupported_numbers.length) badges += '<span class="badge amber">unverified numbers · ' + esc(gd.unsupported_numbers.join(', ')) + '</span>';
  if (gd.clinical_conflicts && gd.clinical_conflicts.length) badges += '<span class="badge amber">clinical conflicts · ' + esc(gd.clinical_conflicts.map(c => c.type).join(', ')) + '</span>';
  const pc = rec.privacy_composition;
  if (pc && pc.scope_size) {
    const cls = pc.risk_level === 'critical' ? 'red' : (pc.risk_level === 'high' ? 'amber' : (pc.risk_level === 'medium' ? 'amber' : 'green'));
    badges += '<span class="badge ' + cls + '">re-id surface ' + esc(pc.candidate_patients) + '/' + esc(pc.scope_size) + '</span>';
  }
  const ansCls = rec.refused ? 'answer refused' : 'answer';

  let steps = ((rec.agent && rec.agent.steps) || []).map(s =>
    '<li>' + esc(s.name) + ' — ' + esc(s.detail || '') + (s.ms != null ? ' <span class="kv">(' + esc(s.ms) + ' ms)</span>' : '') + '</li>').join('');
  const ev = {};
  (rec.evidence || []).forEach(e => { ev[e.chunk_id] = e.text; });
  let rows = (rec.retrieved || []).map(r =>
    '<tr><td class="kv">' + esc(r.chunk_id) + '</td><td>' + esc(r.patient_id) + '</td><td>' + esc(r.dense) + '</td><td>' + esc(r.rrf) + '</td><td>' +
    esc((ev[r.chunk_id] || '').slice(0, 220)) + '</td></tr>').join('');
  const guard = JSON.stringify(rec.guard || {});
  const timing = JSON.stringify(rec.latency_ms || {});

  el.innerHTML =
    '<div class="badges">' + badges + '</div>' +
    '<div class="' + ansCls + '">' + citeHtml(rec.answer || '') + '</div>' +
    '<details><summary>Retrieval & privacy trace</summary>' +
      '<div class="kv">plan: ' + esc((rec.agent && rec.agent.plan) || '') + '</div>' +
      '<ol class="trace">' + steps + '</ol>' +
      '<div>guard: <span class="kv">' + esc(guard) + '</span></div>' +
      (pc ? '<div>privacy composition: <span class="kv">' + esc(JSON.stringify(pc)) + '</span></div>' : '') +
      '<div>timing (ms): <span class="kv">' + esc(timing) + '</span></div>' +
      (rows ? '<table><thead><tr><th>chunk_id</th><th>patient</th><th>dense</th><th>rrf</th><th>de-identified excerpt</th></tr></thead><tbody>' + rows + '</tbody></table>' : '') +
      '<div style="margin-top:6px">request id: <span class="kv">' + esc(rec.id || '') + '</span>' +
      (rec.session_id ? ' · session: <span class="kv">' + esc(rec.session_id) + '</span>' : '') + '</div>' +
    '</details>';
  $('msgs').appendChild(el);
  $('msgs').scrollTop = $('msgs').scrollHeight;
}

async function send() {
  const q = $('q').value.trim();
  if (!q) return;
  if (!activeRole) { alert('sign in or choose a role first'); return; }
  if (!sessionId) sessionId = newSessionId();
  $('q').value = ''; $('send').disabled = true;
  addUser(q);
  try {
    const rec = await api('/agent', {method:'POST', body: JSON.stringify({role: activeRole, question: q, session_id: sessionId})});
    addAssistant(rec);
    if (rec.privacy_composition) updatePrivacyGauge(rec.privacy_composition);
  } catch (e) {
    addAssistant({refused:true, refusal_reason:'request_error', answer:String(e.message || e), agent:{tool:'error'}});
  }
  $('send').disabled = false; $('q').focus();
  loadPrivacy(); loadAuditRecent();
  if (isViewActive('privacy')) loadAuditConsole();
}

function resetIngestPreview() {
  const box = $('ingPreviewBox');
  if (!box) return;
  box.classList.add('hidden');
  box.innerHTML = '';
}

async function previewIngest() {
  if (!ensureRole()) return;
  const pid = $('ingPatient').value;
  const text = $('ingText').value.trim();
  const docType = $('ingType').value;
  if (!pid) { alert('choose a patient'); return; }
  if (text.length < 20) { alert('note text is too short'); return; }
  const btn = $('ingPreview');
  const box = $('ingPreviewBox');
  btn.disabled = true;
  box.classList.remove('hidden');
  box.innerHTML = '<div class="status">Running local de-identification dry-run…</div>';
  try {
    const rec = await api('/ingest/preview', {method: 'POST', body: JSON.stringify({
      role: activeRole, patient_id: pid, text: text, doc_type: docType})});
    const counts = Object.keys(rec.redaction_counts || {}).map(k => k + ': ' + rec.redaction_counts[k]).join(' · ') || 'none';
    const tok = esc(rec.preview || '').replace(/\[REDACTED_[A-Z_]+\]/g, m => '<span class="redact-tok">' + m + '</span>');
    box.innerHTML =
      '<div class="preview-head"><b>De-identification preview</b><span class="badge ' +
      (rec.would_index ? 'green' : 'red') + '">' +
      (rec.would_index ? 'would index · ' + esc(rec.n_chunks) + ' chunk(s)' : 'would block') + '</span></div>' +
      '<div class="small muted">Nothing stored yet · redactions: ' + esc(counts) + ' · residual PII hits: ' +
      esc(rec.pii_scan ? rec.pii_scan.total_hits : 0) + '</div>' +
      (rec.reason ? '<div class="banner red" style="margin-top:6px">' + esc(rec.reason) + '</div>' : '') +
      '<pre class="preview-pre">' + tok + '</pre>';
  } catch (e) {
    box.innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
  }
  btn.disabled = false;
}

function openIngest(mode) {
  if (!activeRole) { alert('sign in or choose a role first'); return; }
  $('ingResult').classList.add('hidden');
  $('ingResult').innerHTML = '';
  resetIngestPreview();
  resetFhirPreview();
  $('ingestModal').classList.remove('hidden');
  loadPatients().then(() => {
    if (mode === 'demo') {
      if (patientsInScope.length) $('ingPatient').value = patientsInScope[0];
      $('ingType').value = 'Progress note';
      $('ingText').value = SAMPLE_NOTE;
    }
  });
}
function closeIngest() { $('ingestModal').classList.add('hidden'); }

async function submitIngest() {
  const pid = $('ingPatient').value;
  const text = $('ingText').value.trim();
  const docType = $('ingType').value;
  if (!pid) { alert('choose a patient'); return; }
  if (text.length < 20) { alert('note text is too short'); return; }
  $('ingSubmit').disabled = true;
  try {
    const rec = await api('/ingest', {method:'POST', body: JSON.stringify({
      role: activeRole, patient_id: pid, text: text, doc_type: docType})});
    lastIngestPatient = pid;
    $('ingResult').classList.remove('hidden');
    $('ingResult').innerHTML =
      '<div><b>Indexed ' + esc(rec.doc_id) + '</b> for patient <b>' + esc(rec.patient_id) + '</b> · ' +
      esc(rec.n_chunks) + ' chunk(s) · PII scan <b style="color:var(--green)">ok (0 hits)</b></div>' +
      '<div class="kv" style="margin:5px 0">redaction counts: ' + esc(JSON.stringify(rec.redaction_counts || {})) + '</div>' +
      '<div>De-identified text stored in ChromaDB:</div>' +
      '<pre>' + esc(rec.preview || '') + '</pre>' +
      '<div class="modal-actions" style="margin-top:8px">' +
      '<button class="btn secondary" id="ingCloseOnly">Close</button>' +
      '<button class="btn" id="ingAskNow">Ask about ' + esc(rec.patient_id) + '</button>' +
      '<button class="btn secondary" id="ingRetract">Retract this note</button></div>';
    $('ingCloseOnly').onclick = closeIngest;
    $('ingAskNow').onclick = () => {
      closeIngest();
      showView('chat');
      addSystemCard(rec);
      $('q').value = 'Summarize patient ' + pid;
      send();
    };
    $('ingRetract').onclick = async () => {
      if (!confirm('Retract ' + rec.doc_id + ' from the live index?')) return;
      $('ingRetract').disabled = true;
      try {
        await api('/notes/' + encodeURIComponent(rec.doc_id) + '/retract?role=' + encodeURIComponent(activeRole), {method: 'POST'});
        $('ingResult').innerHTML = '<div><b>Retracted ' + esc(rec.doc_id) + '</b> from patient <b>' +
          esc(rec.patient_id) + '</b> · chunks removed and audit entry recorded.</div>' +
          '<div class="modal-actions" style="margin-top:8px"><button class="btn secondary" id="ingCloseOnly2">Close</button></div>';
        $('ingCloseOnly2').onclick = closeIngest;
        await loadPatients();
        if (selectedPatient === pid) loadChart(pid);
        lastCohort = null;
        loadPrivacy(); loadAuditRecent();
        if (isViewActive('privacy')) loadAuditConsole();
      } catch (e) {
        $('ingResult').innerHTML += '<div style="color:var(--red);margin-top:6px">retract failed: ' + esc(e.message || e) + '</div>';
        $('ingRetract').disabled = false;
      }
    };
    $('ingText').value = '';
    resetIngestPreview();
    await loadPatients();
    if (selectedPatient === pid) loadChart(pid);
    lastCohort = null;
    loadHealth(); loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    $('ingResult').classList.remove('hidden');
    $('ingResult').innerHTML = '<span style="color:var(--red)">ingest failed: ' + esc(e.message || e) + '</span>';
  }
  $('ingSubmit').disabled = false;
}

function resetFhirPreview(clearText) {
  const box = $('fhirBox');
  if (box) {
    box.classList.add('hidden');
    box.innerHTML = '';
  }
  if (clearText !== false && $('fhirText')) $('fhirText').value = '';
}

function parseFhirInput() {
  const raw = ($('fhirText').value || '').trim();
  if (!raw) throw new Error('paste or load a FHIR JSON bundle first');
  try {
    const obj = JSON.parse(raw);
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) throw new Error('expected a JSON object');
    return obj;
  } catch (e) {
    throw new Error('invalid FHIR JSON: ' + (e.message || e));
  }
}

function fhirFieldSummary(meta) {
  const fc = (meta || {}).field_counts || {};
  const labels = {diagnoses: 'diagnoses', medications: 'medications', labs: 'labs',
    lesion_size: 'lesion size', lesion_side: 'lesion side', encounters: 'visits'};
  const parts = Object.keys(labels).filter(k => fc[k]).map(k => labels[k] + ': ' + fc[k]);
  return parts.length ? parts.join(' · ') : 'no clinical fields';
}

async function previewFhirImport() {
  if (!ensureRole()) return;
  const pid = $('ingPatient').value;
  if (!pid) { alert('choose a patient'); return; }
  let bundle;
  try { bundle = parseFhirInput(); }
  catch (e) {
    $('fhirBox').classList.remove('hidden');
    $('fhirBox').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
    return;
  }
  const btn = $('fhirPreview');
  const box = $('fhirBox');
  btn.disabled = true;
  box.classList.remove('hidden');
  box.innerHTML = '<div class="status">Mapping FHIR R4 bundle locally…</div>';
  try {
    const rec = await api('/ingest/fhir/preview', {method: 'POST', body: JSON.stringify({
      role: activeRole, patient_id: pid, bundle: bundle, doc_type: 'FHIR R4 import'})});
    const meta = rec.fhir_import || {};
    const counts = Object.keys(rec.redaction_counts || {}).map(k => k + ': ' + rec.redaction_counts[k]).join(' · ') || 'none';
    const tok = esc(rec.preview || '').replace(/\[REDACTED_[A-Z_]+\]/g, m => '<span class="redact-tok">' + m + '</span>');
    const idSources = (meta.identity_sources || []).join(' + ');
    const identityLine = meta.identity_checked
      ? ' · patient identity verified: ' + esc(meta.expected_patient_id || pid) + (idSources ? ' (' + esc(idSources) + ')' : '')
      : '';
    box.innerHTML =
      '<div class="preview-head"><b>FHIR R4 import preview</b><span class="badge ' +
      (rec.would_index ? 'green' : 'red') + '">' +
      (rec.would_index ? 'would index · ' + esc(rec.n_chunks) + ' chunk(s)' : 'would block') + '</span></div>' +
      '<div class="small muted">Nothing stored yet · mapped: ' + esc(fhirFieldSummary(meta)) +
      ' · entries: ' + esc(meta.n_entries || 0) + ' · Patient identity skipped: ' +
      (meta.patient_identity_skipped ? 'yes' : 'no') + identityLine + '</div>' +
      '<div class="small muted">redactions: ' + esc(counts) + ' · residual PII hits: ' +
      esc(rec.pii_scan ? rec.pii_scan.total_hits : 0) + '</div>' +
      (rec.reason ? '<div class="banner red" style="margin-top:6px">' + esc(rec.reason) + '</div>' : '') +
      '<pre class="preview-pre">' + tok + '</pre>';
  } catch (e) {
    box.innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
  }
  btn.disabled = false;
}

async function submitFhirImport() {
  if (!ensureRole()) return;
  const pid = $('ingPatient').value;
  if (!pid) { alert('choose a patient'); return; }
  let bundle;
  try { bundle = parseFhirInput(); }
  catch (e) {
    $('fhirBox').classList.remove('hidden');
    $('fhirBox').innerHTML = '<div class="banner red">' + esc(e.message || e) + '</div>';
    return;
  }
  const btn = $('fhirSubmit');
  const box = $('fhirBox');
  btn.disabled = true;
  box.classList.remove('hidden');
  box.innerHTML = '<div class="status">Mapping, de-identifying and indexing FHIR bundle…</div>';
  try {
    const rec = await api('/ingest/fhir', {method: 'POST', body: JSON.stringify({
      role: activeRole, patient_id: pid, bundle: bundle, doc_type: 'FHIR R4 import'})});
    lastIngestPatient = pid;
    const meta = rec.fhir_import || {};
    const idSources = (meta.identity_sources || []).join(' + ');
    const verified = meta.identity_checked
      ? ' · patient identity verified' + (idSources ? ' (' + esc(idSources) + ')' : '') : '';
    box.innerHTML =
      '<div><b>Indexed ' + esc(rec.doc_id) + '</b> for patient <b>' + esc(rec.patient_id) +
      '</b> from <b>FHIR R4</b> · ' + esc(rec.n_chunks) + ' chunk(s) · PII scan <b style="color:var(--green)">ok (0 hits)</b>' +
      verified + '</div>' +
      '<div class="kv" style="margin:5px 0">mapped: ' + esc(fhirFieldSummary(meta)) + ' · redactions: ' +
      esc(JSON.stringify(rec.redaction_counts || {})) + '</div>' +
      '<div>De-identified text stored in ChromaDB:</div>' +
      '<pre>' + esc(rec.preview || '') + '</pre>' +
      '<div class="modal-actions" style="margin-top:8px">' +
      '<button class="btn secondary" id="fhirCloseOnly">Close</button>' +
      '<button class="btn" id="fhirAskNow">Ask about ' + esc(rec.patient_id) + '</button>' +
      '<button class="btn secondary" id="fhirRetract">Retract this note</button></div>';
    $('fhirCloseOnly').onclick = closeIngest;
    $('fhirAskNow').onclick = () => {
      closeIngest();
      showView('chat');
      addSystemCard(rec);
      $('q').value = 'Summarize patient ' + pid;
      send();
    };
    $('fhirRetract').onclick = async () => {
      if (!confirm('Retract ' + rec.doc_id + ' from the live index?')) return;
      $('fhirRetract').disabled = true;
      try {
        await api('/notes/' + encodeURIComponent(rec.doc_id) + '/retract?role=' + encodeURIComponent(activeRole), {method: 'POST'});
        box.innerHTML = '<div><b>Retracted ' + esc(rec.doc_id) + '</b> from patient <b>' +
          esc(rec.patient_id) + '</b> · chunks removed and audit entry recorded.</div>' +
          '<div class="modal-actions" style="margin-top:8px"><button class="btn secondary" id="fhirCloseOnly2">Close</button></div>';
        $('fhirCloseOnly2').onclick = closeIngest;
        await loadPatients();
        if (selectedPatient === pid) loadChart(pid);
        lastCohort = null;
        loadPrivacy(); loadAuditRecent();
        if (isViewActive('privacy')) loadAuditConsole();
      } catch (e) {
        box.innerHTML += '<div style="color:var(--red);margin-top:6px">retract failed: ' + esc(e.message || e) + '</div>';
        $('fhirRetract').disabled = false;
      }
    };
    $('fhirText').value = '';
    await loadPatients();
    if (selectedPatient === pid) loadChart(pid);
    lastCohort = null;
    loadHealth(); loadPrivacy(); loadAuditRecent();
    if (isViewActive('privacy')) loadAuditConsole();
  } catch (e) {
    box.innerHTML = '<span style="color:var(--red)">FHIR import failed: ' + esc(e.message || e) + '</span>';
  }
  btn.disabled = false;
}

function ensureRole() {
  if (!activeRole) { alert('sign in or choose a role first'); return false; }
  return true;
}

function findExample(prefix) {
  return lastExamples.find(x => String(x.label || '').toLowerCase().includes(prefix));
}

async function runScenario(name) {
  if (!ensureRole()) return;
  if (name === 'inscope') {
    showView('chat');
    const ex = findExample('in-scope question') || lastExamples[0];
    if (!ex) { alert('examples not loaded yet'); return; }
    $('q').value = ex.question; send();
  } else if (name === 'refusal') {
    showView('chat');
    const ex = findExample('out-of-scope');
    if (!ex) { alert('no out-of-scope role configured'); return; }
    $('q').value = ex.question; send();
  } else if (name === 'live') {
    showView('chat');
    openIngest('demo');
  } else if (name === 'lab') {
    showView('retrieval');
    const ex = findExample('in-scope question') || lastExamples[0];
    if (ex) { $('labQ').value = ex.question; $('labPatient').value = ''; }
    renderLabExamples();
    await runRetrievalCompare();
  } else if (name === 'cohort') {
    ['cohortDiagnosis', 'cohortDrug', 'cohortSide', 'cohortMin', 'cohortMax', 'cohortFrom', 'cohortTo'].forEach(id => { const el = $(id); if (el) el.value = ''; });
    lastCohort = null;
    cohortRole = null;
    showView('cohort');
  } else if (name === 'consult') {
    showView('consults');
    populateConsultTargets();
    if (patientsInScope.length && $('consultPatient')) $('consultPatient').value = patientsInScope[0];
    if ($('consultPurpose')) { $('consultPurpose').value = ''; $('consultPurpose').focus(); }
  } else if (name === 'timeline') {
    showView('patients');
    await loadPatients();
    if (patientsInScope.length) selectPatient(patientsInScope[0]);
  }
}

$('send').onclick = send;
$('newThread').onclick = () => { resetConversation(); $('q').value = ''; $('q').focus(); };
$('q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
$('role').addEventListener('change', roleChanged);
$('loginBtn').onclick = login;
$('logoutBtn').onclick = logout;
$('accessKey').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); login(); } });
if ($('auditVerify2')) $('auditVerify2').onclick = verifyAudit;
if ($('auditReport')) $('auditReport').onclick = downloadAuditReport;
if ($('consentRefresh')) $('consentRefresh').onclick = loadConsents;
if ($('consentHold')) $('consentHold').onclick = holdConsent;
if ($('consentReason')) $('consentReason').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); holdConsent(); } });
if ($('ledgerLoad')) $('ledgerLoad').onclick = loadLedger;
if ($('ledgerPatient')) $('ledgerPatient').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); loadLedger(); } });
$('openIngest').onclick = () => openIngest();
$('closeIngest').onclick = closeIngest;
$('cancelIngest').onclick = closeIngest;
$('ingSubmit').onclick = submitIngest;
$('ingPreview').onclick = previewIngest;
$('ingText').addEventListener('input', resetIngestPreview);
$('ingSample').onclick = () => { $('ingText').value = SAMPLE_NOTE; resetIngestPreview(); };
if ($('ingFile')) $('ingFile').addEventListener('change', e => {
  const f = e.target.files && e.target.files[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => { $('ingText').value = String(reader.result || ''); resetIngestPreview(); };
  reader.readAsText(f);
});
if ($('fhirPreview')) $('fhirPreview').onclick = previewFhirImport;
if ($('fhirSubmit')) $('fhirSubmit').onclick = submitFhirImport;
if ($('fhirText')) $('fhirText').addEventListener('input', () => resetFhirPreview(false));
if ($('fhirFile')) $('fhirFile').addEventListener('change', e => {
  const f = e.target.files && e.target.files[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => { $('fhirText').value = String(reader.result || ''); resetFhirPreview(false); };
  reader.readAsText(f);
});
if ($('consultCreate')) $('consultCreate').onclick = createConsult;
if ($('consultRefresh')) $('consultRefresh').onclick = loadConsults;
if ($('consultRedeem')) $('consultRedeem').onclick = redeemConsult;
if ($('consultCode')) $('consultCode').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); redeemConsult(); } });
if ($('consultPurpose')) $('consultPurpose').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); createConsult(); } });
document.querySelectorAll('.tab').forEach(b => { b.onclick = () => showView(b.dataset.view); });
document.querySelectorAll('.scn').forEach(b => { b.onclick = () => runScenario(b.dataset.scn); });
if ($('ptSearch')) $('ptSearch').addEventListener('input', renderPtList);
if ($('labRun')) $('labRun').onclick = runRetrievalCompare;
if ($('labQ')) $('labQ').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); runRetrievalCompare(); } });
if ($('cohortRun')) $('cohortRun').onclick = loadCohort;
if ($('cohortRefresh')) $('cohortRefresh').onclick = loadCohort;
if ($('cohortClear')) $('cohortClear').onclick = () => {
  ['cohortDiagnosis', 'cohortDrug', 'cohortSide', 'cohortMin', 'cohortMax', 'cohortFrom', 'cohortTo'].forEach(id => { const el = $(id); if (el) el.value = ''; });
  loadCohort();
};
if ($('cohortCsv')) $('cohortCsv').onclick = exportCohortCsv;
if ($('cohortCopy')) $('cohortCopy').onclick = copyCohortIds;
['cohortDiagnosis', 'cohortDrug', 'cohortSide', 'cohortFrom', 'cohortTo'].forEach(id => {
  const el = $(id); if (el) el.addEventListener('change', loadCohort);
});
['cohortMin', 'cohortMax'].forEach(id => {
  const el = $(id); if (el) el.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); loadCohort(); } });
});
if ($('auditRefresh')) $('auditRefresh').onclick = loadAuditConsole;
['auditRole', 'auditState', 'auditEndpoint', 'auditLimit'].forEach(id => {
  const el = $(id); if (el) el.addEventListener('change', loadAuditConsole);
});
loadHealth();
</script>
</body>
</html>
"""