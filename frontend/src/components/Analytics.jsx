import React, { useEffect, useMemo, useState } from 'react';
import { BarChart3, RefreshCw, Database, CheckCircle2, AlertTriangle } from 'lucide-react';

export default function Analytics({ api, submissions, notify }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [component, setComponent] = useState('');
  const [severity, setSeverity] = useState('');
  const [priority, setPriority] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [exceptionType, setExceptionType] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [rootCause, setRootCause] = useState('');
  const [resolution, setResolution] = useState('');
  const [confirmedFix, setConfirmedFix] = useState('');
  const [confirm, setConfirm] = useState(false);
  const [growth, setGrowth] = useState([]);

  const load = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (component) params.set('component', component);
      if (severity) params.set('severity', severity);
      if (priority) params.set('priority', priority);
      if (dateFrom) params.set('date_from', dateFrom);
      if (dateTo) params.set('date_to', dateTo);
      if (exceptionType.trim()) params.set('exception_type', exceptionType.trim());
      const [analyticsRes, growthRes] = await Promise.all([
        fetch(`${api}/analytics/defect-patterns?${params}`), fetch(`${api}/knowledge/growth`)
      ]);
      const a = await analyticsRes.json(); const g = await growthRes.json();
      if (!analyticsRes.ok) throw new Error(a.detail || 'Analytics unavailable');
      setData(a); setGrowth(Array.isArray(g) ? g : []);
    } catch (e) { notify(`Analytics error: ${e.message}`); }
    finally { setLoading(false); }
  };
  useEffect(() => { load(); }, [component, severity, priority, dateFrom, dateTo, exceptionType]);

  const selected = useMemo(() => (submissions || []).find(x => String(x.id) === String(selectedId)), [submissions, selectedId]);
  const approve = async (e) => {
    e.preventDefault();
    if (!selectedId || !confirm) return notify('Select a completed submission and confirm the human review.');
    try {
      const res = await fetch(`${api}/knowledge/growth/approve/${selectedId}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirmed: true, root_cause: rootCause, resolution, confirmed_fix: confirmedFix })
      });
      const result = await res.json();
      if (!res.ok) throw new Error(result.detail || 'Could not index resolution');
      notify(result.message || 'Resolution indexed successfully.');
      setRootCause(''); setResolution(''); setConfirmedFix(''); setConfirm(false); load();
    } catch (e) { notify(`Knowledge growth error: ${e.message}`); }
  };

  const renderBars = (title, items) => (
    <div className="panel" style={{ padding: 20 }}>
      <h3 className="panel-title">{title}</h3>
      {(items || []).length ? items.map(item => (
        <div key={item.label} style={{ margin: '12px 0' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, fontSize: 13 }}>
            <span>{item.label}</span><strong>{item.count}</strong>
          </div>
          <div style={{ height: 8, background: '#e9eef5', borderRadius: 8, marginTop: 6 }}>
            <div style={{ height: 8, width: `${Math.max(3, item.count / Math.max(...items.map(x => x.count), 1) * 100)}%`, background: '#3978ee', borderRadius: 8 }} />
          </div>
        </div>
      )) : <p className="page-description">No matching analyzed submissions yet.</p>}
    </div>
  );

  return <div className="page-container">
    <div className="page-header">
      <div><div className="page-pretitle">MILESTONE 4 · DEFECT INTELLIGENCE</div>
        <h1 className="page-title">Defect Pattern Analytics</h1>
        <p className="page-description">Explore recurring defect patterns and approve verified fixes for knowledge-base growth.</p></div>
      <button className="btn btn-outline" onClick={load} disabled={loading}><RefreshCw size={15}/> Refresh</button>
    </div>
    <div className="kpi-grid">
      <div className="kpi-card"><div className="kpi-label">ANALYZED SUBMISSIONS</div><div className="kpi-value">{data?.total_analyzed ?? '—'}</div></div>
      <div className="kpi-card"><div className="kpi-label">LIKELY DUPLICATES</div><div className="kpi-value">{data?.duplicate_count ?? '—'}</div></div>
      <div className="kpi-card"><div className="kpi-label">KB GROWTH RECORDS</div><div className="kpi-value">{growth.length}</div></div>
      <div className="kpi-card"><div className="kpi-label">INDEXED APPROVED FIXES</div><div className="kpi-value">{growth.filter(x => x.indexed).length}</div></div>
    </div>
    <div className="panel" style={{ padding: 18, marginBottom: 18 }}>
      <div className="panel-header"><div><h3 className="panel-title">Analytics Filters</h3><p className="panel-subtitle">Filters are applied to stored submission analysis records.</p></div><BarChart3 size={20}/></div>
      <div className="form-row">
        <div className="form-group"><label>Component</label><select value={component} onChange={e=>setComponent(e.target.value)}><option value="">All components</option>{['Core','UI','Debug','Text','APT'].map(x=><option key={x}>{x}</option>)}</select></div>
        <div className="form-group"><label>Severity</label><select value={severity} onChange={e=>setSeverity(e.target.value)}><option value="">All severities</option>{['Critical','High','Medium','Low'].map(x=><option key={x}>{x}</option>)}</select></div>
        <div className="form-group"><label>Priority</label><select value={priority} onChange={e=>setPriority(e.target.value)}><option value="">All priorities</option>{['P1','P2','P3','P4'].map(x=><option key={x}>{x}</option>)}</select></div>
        <div className="form-group"><label>Exception contains</label><input value={exceptionType} onChange={e=>setExceptionType(e.target.value)} placeholder="e.g. OutOfMemoryError"/></div>
        <div className="form-group"><label>From date</label><input type="date" value={dateFrom} onChange={e=>setDateFrom(e.target.value)}/></div>
        <div className="form-group"><label>To date</label><input type="date" value={dateTo} onChange={e=>setDateTo(e.target.value)}/></div>
      </div>
    </div>
    <div className="grid-2">
      {renderBars('Component Distribution', data?.component_distribution)}
      {renderBars('Severity Distribution', data?.severity_distribution)}
      {renderBars('Exception Types', data?.exception_distribution)}
      {renderBars('Recurring Component + Error Patterns', data?.recurring_patterns)}
      {renderBars('Common Root Causes', data?.common_root_causes)}
      {renderBars('Monthly Submission Volume', data?.monthly_volume)}
      {renderBars('Semantic Bug Clusters (cosine ≥ 0.78)', data?.semantic_clusters)}
      {renderBars('Priority Distribution', data?.priority_distribution)}
    </div>
    <div className="panel" style={{ padding: 20, marginTop: 18 }}>
      <h3 className="panel-title">Analyzed Defect Records</h3>
      <div style={{ overflowX: 'auto' }}><table className="data-table"><thead><tr><th>Defect</th><th>Component</th><th>Severity</th><th>Exception</th><th>Likely Duplicate</th></tr></thead>
        <tbody>{(data?.records || []).map(r=><tr key={r.id}><td>{r.title}</td><td>{r.component}</td><td>{r.severity}</td><td>{r.exception_type}</td><td>{r.duplicate ? 'Yes' : 'No'}</td></tr>)}</tbody></table></div>
    </div>
    <div className="panel" style={{ padding: 20, marginTop: 18 }}>
      <div className="panel-header"><div><h3 className="panel-title">Knowledge Base Growth · Human Approval</h3><p className="panel-subtitle">Only resolved defects with explicitly confirmed fixes are embedded and added to Qdrant.</p></div><Database size={20}/></div>
      <form onSubmit={approve}>
        <div className="form-group"><label>Completed submission</label><select required value={selectedId} onChange={e=>setSelectedId(e.target.value)}><option value="">Select a submission</option>{(submissions || []).filter(x=>x.status==='completed').map(x=><option key={x.id} value={x.id}>#{x.id} · {x.title}</option>)}</select></div>
        <div className="form-group"><label>Verified root cause</label><textarea required minLength={12} value={rootCause} onChange={e=>setRootCause(e.target.value)} placeholder="Describe the root cause confirmed by a developer or maintainer."/></div>
        <div className="form-group"><label>Resolution summary</label><textarea required minLength={12} value={resolution} onChange={e=>setResolution(e.target.value)} placeholder="Describe the resolution that was applied and verified."/></div>
        <div className="form-group"><label>Confirmed fix details</label><textarea required minLength={12} value={confirmedFix} onChange={e=>setConfirmedFix(e.target.value)} placeholder="Provide the actual code/configuration change and how it was validated."/></div>
        <label style={{display:'flex',gap:10,alignItems:'center',margin:'14px 0'}}><input type="checkbox" checked={confirm} onChange={e=>setConfirm(e.target.checked)}/> I confirm this fix has been reviewed and successfully verified.</label>
        <button className="btn btn-primary" type="submit" disabled={!confirm}><CheckCircle2 size={16}/> Approve & Add to Knowledge Base</button>
      </form>
      {growth.length>0 && <div style={{marginTop:20}}><h4>Approved resolutions</h4>{growth.map(g=><div key={g.id} style={{padding:12,borderTop:'1px solid #e5eaf1',display:'flex',justifyContent:'space-between',gap:12,alignItems:'center'}}><div><strong>{g.source_id}</strong> — {g.resolution}</div><span className={`badge ${g.indexed ? 'badge-success' : 'badge-warning'}`}>{g.indexed ? 'Indexed' : 'Pending / Retry'}</span></div>)}</div>}
    </div>
  </div>;
}
