import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  MarkerType,
  useNodesState,
  useEdgesState,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  Sparkles,
  GitMerge,
  ArrowRightLeft,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  RefreshCw,
  Layers,
  History,
  ShieldAlert,
  Check,
  Eye,
  EyeOff,
} from 'lucide-react';
import { api } from './api';
import './App.css';

const SERVICE_COLORS = [
  '#38bdf8', // sky
  '#34d399', // emerald
  '#a78bfa', // violet
  '#f472b6', // pink
  '#fbbf24', // amber
  '#fb923c', // orange
];

function getClusterColor(clusterId, serviceIds) {
  if (clusterId === 'shared-kernel') return '#f59e0b';
  if (clusterId === 'infrastructure') return '#64748b';
  const idx = serviceIds.indexOf(clusterId);
  return SERVICE_COLORS[(idx >= 0 ? idx : 0) % SERVICE_COLORS.length];
}

function buildAssignmentMap(graphNodes, activePlan) {
  const map = {};
  if (activePlan?.microservices) {
    for (const svc of activePlan.microservices) {
      for (const cls of svc.classes || []) {
        map[cls.full_name] = svc.service_id;
      }
    }
    const sharedSet = new Set(activePlan.shared_kernel || []);
    for (const n of graphNodes) {
      if (!map[n.full_name]) {
        map[n.full_name] = sharedSet.has(n.name) ? 'shared-kernel' : 'infrastructure';
      }
    }
    return map;
  }

  for (const n of graphNodes) {
    map[n.full_name] = n.cluster_id || 'infrastructure';
  }
  return map;
}

function buildFlowElements(graphNodes, graphEdges, activePlan, showSystemNodes) {
  if (!graphNodes.length) return { flowNodes: [], flowEdges: [] };

  const assignmentMap = buildAssignmentMap(graphNodes, activePlan);
  const serviceIds = (activePlan?.microservices || []).map((s) => s.service_id);

  // Group nodes by cluster for clean non-overlapping visual layout
  const groups = {};
  for (const n of graphNodes) {
    const cid = assignmentMap[n.full_name] || 'infrastructure';
    if (!showSystemNodes && (cid === 'shared-kernel' || cid === 'infrastructure')) {
      continue;
    }
    if (!groups[cid]) groups[cid] = [];
    groups[cid].push(n);
  }

  const orderedClusterIds = [
    ...serviceIds.filter((id) => groups[id]?.length),
    ...Object.keys(groups).filter(
      (id) => !serviceIds.includes(id) && id !== 'shared-kernel' && id !== 'infrastructure'
    ),
  ];

  const flowNodes = [];
  const colSpacing = 320;
  const rowSpacing = 92;

  // Position domain microservices side-by-side
  orderedClusterIds.forEach((cid, colIdx) => {
    const list = groups[cid];
    const color = getClusterColor(cid, serviceIds);
    list.forEach((n, rowIdx) => {
      flowNodes.push({
        id: n.full_name,
        position: { x: colIdx * colSpacing + 40, y: rowIdx * rowSpacing + 50 },
        data: {
          label: (
            <div style={{ textAlign: 'left', lineHeight: 1.25 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                <strong style={{ fontSize: 12, color: '#f8fafc' }}>{n.name}</strong>
                <span
                  style={{
                    fontSize: 9,
                    padding: '1px 5px',
                    borderRadius: 4,
                    background: '#0f172a',
                    color,
                    border: `1px solid ${color}`,
                  }}
                >
                  {cid}
                </span>
              </div>
              <div style={{ fontSize: 10, color: '#94a3b8', marginTop: 3 }}>
                {n.layer}
                {n.table_name ? ` · tbl:${n.table_name}` : ''}
                {n.is_transactional ? ' · @Tx' : ''}
              </div>
            </div>
          ),
          rawNode: n,
          clusterId: cid,
        },
        style: {
          width: 225,
          padding: '8px 10px',
          borderRadius: 8,
          background: '#111827',
          border: `2px solid ${color}`,
          boxShadow: '0 4px 12px rgba(0,0,0,0.35)',
        },
      });
    });
  });

  // Position Shared Kernel & Infrastructure along bottom strip if visible
  const maxDomainRows = Math.max(
    3,
    ...orderedClusterIds.map((cid) => groups[cid]?.length || 0)
  );
  const bottomY = maxDomainRows * rowSpacing + 110;
  let bottomX = 40;

  ['shared-kernel', 'infrastructure'].forEach((sysId) => {
    const list = groups[sysId] || [];
    const color = getClusterColor(sysId, serviceIds);
    list.forEach((n) => {
      flowNodes.push({
        id: n.full_name,
        position: { x: bottomX, y: bottomY },
        data: {
          label: (
            <div style={{ textAlign: 'left', lineHeight: 1.25 }}>
              <strong style={{ fontSize: 11, color: '#cbd5e1' }}>{n.name}</strong>
              <div style={{ fontSize: 9, color }}>{sysId} · {n.layer}</div>
            </div>
          ),
          rawNode: n,
          clusterId: sysId,
        },
        style: {
          width: 195,
          padding: '7px 9px',
          borderRadius: 8,
          background: '#0f172a',
          border: `1px dashed ${color}`,
          opacity: 0.85,
        },
      });
      bottomX += 220;
    });
  });

  const visibleIds = new Set(flowNodes.map((n) => n.id));
  const flowEdges = graphEdges
    .filter((e) => visibleIds.has(e.source) && visibleIds.has(e.target))
    .map((e, idx) => {
      const srcCid = assignmentMap[e.source];
      const dstCid = assignmentMap[e.target];
      const isSystem =
        srcCid === 'shared-kernel' ||
        dstCid === 'shared-kernel' ||
        srcCid === 'infrastructure' ||
        dstCid === 'infrastructure';
      const isCrossService = !isSystem && srcCid !== dstCid;

      return {
        id: `e-${idx}-${e.source}-${e.target}`,
        source: e.source,
        target: e.target,
        animated: isCrossService,
        label: isCrossService ? `${e.relation_type} (${e.weight})` : undefined,
        labelStyle: isCrossService
          ? { fill: '#fecaca', fontSize: 10, fontWeight: 700 }
          : undefined,
        labelBgStyle: isCrossService
          ? { fill: '#450a0a', fillOpacity: 0.9 }
          : undefined,
        style: {
          stroke: isCrossService ? '#f43f5e' : '#475569',
          strokeWidth: isCrossService ? 2.4 : 1.2,
          strokeDasharray: isCrossService ? '6 4' : undefined,
          opacity: isCrossService ? 1 : 0.65,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: isCrossService ? '#f43f5e' : '#475569',
        },
      };
    });

  return { flowNodes, flowEdges };
}

export default function App() {
  const [projectId, setProjectId] = useState('spring-petclinic');
  const [resolution, setResolution] = useState(1.0);
  const [graph, setGraph] = useState({ nodes: [], edges: [] });
  const [plan, setPlan] = useState(null);
  const [aiResult, setAiResult] = useState(null);
  const [simulation, setSimulation] = useState(null);
  const [decisions, setDecisions] = useState([]);

  const [rightTab, setRightTab] = useState('ai'); // 'impact' | 'ai' | 'decisions'
  const [showSystemNodes, setShowSystemNodes] = useState(false);
  const [busyMsg, setBusyMsg] = useState('');
  const [error, setError] = useState('');

  // Simulator inputs
  const [mergeSource, setMergeSource] = useState('');
  const [mergeTarget, setMergeTarget] = useState('');
  const [moveClassName, setMoveClassName] = useState('');
  const [moveTargetSvc, setMoveTargetSvc] = useState('ms-1');
  const [pendingSimPayload, setPendingSimPayload] = useState(null);

  // Decision log form
  const [author, setAuthor] = useState('Architect');
  const [decisionComment, setDecisionComment] = useState('');

  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);

  const activePlan = simulation ? simulation.after_plan : plan;
  const serviceIds = useMemo(
    () => (activePlan?.microservices || []).map((s) => s.service_id),
    [activePlan]
  );

  // Sync React Flow graph whenever graph data, active plan, or toggle changes
  useEffect(() => {
    const { flowNodes, flowEdges } = buildFlowElements(
      graph.nodes,
      graph.edges,
      activePlan,
      showSystemNodes
    );
    setNodes(flowNodes);
    setEdges(flowEdges);
  }, [graph, activePlan, showSystemNodes, setNodes, setEdges]);

  // Keep merge/move dropdowns initialized to valid defaults
  useEffect(() => {
    if (serviceIds.length >= 2) {
      if (!serviceIds.includes(mergeSource)) setMergeSource(serviceIds[serviceIds.length - 1]);
      if (!serviceIds.includes(mergeTarget)) setMergeTarget(serviceIds[0]);
    }
    if (graph.nodes.length && !moveClassName) {
      setMoveClassName(graph.nodes[0].name);
    }
  }, [serviceIds, graph.nodes, mergeSource, mergeTarget, moveClassName]);

  const loadWorkspace = useCallback(async (pid, resValue) => {
    setError('');
    setBusyMsg('Loading graph & metrics from Neo4j...');
    try {
      const [g, simBaseline, dec] = await Promise.all([
        api.getGraph(pid),
        api.simulate({ projectId: pid, baselineResolution: resValue }),
        api.listDecisions(pid),
      ]);
      setGraph(g);
      setPlan(simBaseline.after_plan);
      setSimulation(null);
      setPendingSimPayload(null);
      setDecisions(dec.decisions || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  }, []);

  useEffect(() => {
    loadWorkspace(projectId, resolution);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleAnalyze = async () => {
    setError('');
    setBusyMsg('Parsing Java AST with Tree-sitter & saving to Neo4j...');
    try {
      await api.analyze(projectId);
      const clustered = await api.cluster(projectId, resolution);
      const [g, dec] = await Promise.all([
        api.getGraph(projectId),
        api.listDecisions(projectId),
      ]);
      setGraph(g);
      setPlan(clustered);
      setAiResult(null);
      setSimulation(null);
      setDecisions(dec.decisions || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  };

  const handleRunLouvain = async (resVal = resolution) => {
    setError('');
    setBusyMsg(`Running Louvain clustering (resolution=${resVal})...`);
    try {
      const clustered = await api.cluster(projectId, resVal);
      const g = await api.getGraph(projectId);
      setGraph(g);
      setPlan(clustered);
      setSimulation(null);
      setPendingSimPayload(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  };

  const handleRunAI = async () => {
    setError('');
    setBusyMsg('Running local Ollama (qwen2.5-coder:3b) on GPU...');
    try {
      const rec = await api.recommend(projectId, resolution);
      const g = await api.getGraph(projectId);
      setGraph(g);
      setPlan(rec);
      setAiResult(rec);
      setSimulation(null);
      setRightTab('ai');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  };

  const handleSimulateMerge = async () => {
    if (!mergeSource || !mergeTarget || mergeSource === mergeTarget) {
      setError('Select two different services to merge.');
      return;
    }
    setError('');
    setBusyMsg(`Simulating merge ${mergeSource} -> ${mergeTarget}...`);
    const payload = {
      projectId,
      baselineResolution: resolution,
      merges: [{ source_service: mergeSource, target_service: mergeTarget }],
      classMoves: {},
      applyToGraph: false,
    };
    try {
      const sim = await api.simulate(payload);
      setSimulation(sim);
      setPendingSimPayload(payload);
      setRightTab('impact');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  };

  const handleSimulateMove = async () => {
    if (!moveClassName || !moveTargetSvc.trim()) {
      setError('Select a class and enter a target service ID.');
      return;
    }
    setError('');
    setBusyMsg(`Simulating moving ${moveClassName} -> ${moveTargetSvc}...`);
    const payload = {
      projectId,
      baselineResolution: resolution,
      merges: [],
      classMoves: { [moveClassName]: moveTargetSvc.trim() },
      applyToGraph: false,
    };
    try {
      const sim = await api.simulate(payload);
      setSimulation(sim);
      setPendingSimPayload(payload);
      setRightTab('impact');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  };

  const handleApplySimulation = async () => {
    if (!pendingSimPayload || !simulation) return;
    setError('');
    setBusyMsg('Applying architectural change to Neo4j & logging decision...');
    try {
      const applied = await api.simulate({ ...pendingSimPayload, applyToGraph: true });
      const isMerge = pendingSimPayload.merges?.length > 0;
      await api.saveDecision({
        project_id: projectId,
        action: isMerge ? 'MERGE_SERVICES' : 'MOVE_CLASS',
        author,
        target: simulation.applied_changes.join('; '),
        comment: decisionComment || simulation.impact.reasons.join(' '),
        impact_verdict: simulation.impact.verdict,
      });

      const [g, dec] = await Promise.all([
        api.getGraph(projectId),
        api.listDecisions(projectId),
      ]);
      setGraph(g);
      setPlan(applied.after_plan);
      setSimulation(null);
      setPendingSimPayload(null);
      setDecisions(dec.decisions || []);
      setDecisionComment('');
      setRightTab('decisions');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMsg('');
    }
  };

  const handleQuickDecision = async (action, target, commentText) => {
    setError('');
    try {
      await api.saveDecision({
        project_id: projectId,
        action,
        author,
        target,
        comment: commentText || decisionComment || `${action} on ${target}`,
        impact_verdict: simulation?.impact?.verdict || 'REVIEWED',
      });
      const dec = await api.listDecisions(projectId);
      setDecisions(dec.decisions || []);
      setDecisionComment('');
      setRightTab('decisions');
    } catch (err) {
      setError(err.message);
    }
  };

  const metrics = activePlan?.metrics;
  const aiProfileByService = useMemo(() => {
    const map = {};
    for (const s of aiResult?.microservices || []) {
      if (s.ai_profile) map[s.service_id] = s.ai_profile;
    }
    return map;
  }, [aiResult]);

  return (
    <div className="workbench">
      {/* Top Toolbar */}
      <header className="topbar">
        <div className="brand">
          <Layers size={20} color="#38bdf8" />
          <h1>Mono-Micro</h1>
          <span className="brand-tag">Interactive Migration Advisor</span>
        </div>

        <div className="toolbar-controls">
          <input
            className="input-sm"
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
            style={{ width: 145 }}
            title="Project ID"
          />

          <button className="btn" onClick={handleAnalyze} disabled={!!busyMsg}>
            <RefreshCw size={14} /> Re-Analyze AST
          </button>

          <div className="slider-group">
            <span>Resolution γ:</span>
            <input
              type="range"
              min="0.5"
              max="2.0"
              step="0.1"
              value={resolution}
              onChange={(e) => setResolution(parseFloat(e.target.value))}
            />
            <strong>{resolution.toFixed(1)}</strong>
            <button
              className="btn btn-primary btn-xs"
              onClick={() => handleRunLouvain(resolution)}
              disabled={!!busyMsg}
            >
              Cluster
            </button>
          </div>

          <button className="btn btn-ai" onClick={handleRunAI} disabled={!!busyMsg}>
            <Sparkles size={14} /> Local AI (Ollama)
          </button>
        </div>
      </header>

      {/* KPI Strip */}
      <div className="kpi-strip">
        <div className="kpi-pill">
          <span className="kpi-label">Modularity Q</span>
          <span className="kpi-val">{metrics ? metrics.modularity : '—'}</span>
        </div>
        <div className="kpi-pill">
          <span className="kpi-label">Avg Cohesion</span>
          <span
            className={`kpi-val ${
              metrics?.avg_cohesion >= 0.85 ? 'good' : metrics?.avg_cohesion >= 0.65 ? 'warn' : 'bad'
            }`}
          >
            {metrics ? metrics.avg_cohesion : '—'}
          </span>
        </div>
        <div className="kpi-pill">
          <span className="kpi-label">Services</span>
          <span className="kpi-val">{metrics ? metrics.service_count : '—'}</span>
        </div>
        <div className="kpi-pill">
          <span className="kpi-label">Cross-Service Edges</span>
          <span className={`kpi-val ${metrics?.cross_service_edges === 0 ? 'good' : 'warn'}`}>
            {metrics ? metrics.cross_service_edges : '—'}
          </span>
        </div>
        <div className="kpi-pill">
          <span className="kpi-label">Cycles</span>
          <span className={`kpi-val ${metrics?.circular_dependency_count === 0 ? 'good' : 'bad'}`}>
            {metrics ? metrics.circular_dependency_count : '—'}
          </span>
        </div>
        <div className="kpi-pill">
          <span className="kpi-label">Migration Risks</span>
          <span className={`kpi-val ${metrics?.risk_count === 0 ? 'good' : 'bad'}`}>
            {metrics ? metrics.risk_count : '—'}
          </span>
        </div>
        {busyMsg && (
          <span style={{ marginLeft: 'auto', fontSize: 12, color: '#38bdf8' }}>
            ⏳ {busyMsg}
          </span>
        )}
      </div>

      {error && (
        <div className="error-banner">
          <span>⚠️ {error}</span>
          <button className="btn btn-xs" onClick={() => setError('')}>
            Dismiss
          </button>
        </div>
      )}

      {simulation && (
        <div className="preview-banner">
          <span>
            🔍 <strong>Simulation Preview Active:</strong> {simulation.applied_changes.join(' · ')} — Verdict:{' '}
            <strong>{simulation.impact.verdict}</strong>
          </span>
          <div className="btn-row">
            <button className="btn btn-success btn-xs" onClick={handleApplySimulation} disabled={!!busyMsg}>
              <Check size={12} /> Apply to Neo4j
            </button>
            <button
              className="btn btn-xs"
              onClick={() => {
                setSimulation(null);
                setPendingSimPayload(null);
              }}
            >
              Discard Preview
            </button>
          </div>
        </div>
      )}

      {/* 3-Panel Main Workspace */}
      <div className="main-grid">
        {/* LEFT PANEL: Services & What-If Simulator */}
        <aside className="panel panel-left">
          <div className="section-card">
            <h2 className="section-title">
              <span>What-If Simulator</span>
              <GitMerge size={14} />
            </h2>

            <div className="form-row">
              <label>Merge Services (eliminate cycles)</label>
              <div style={{ display: 'flex', gap: 6 }}>
                <select
                  className="select-sm"
                  style={{ flex: 1 }}
                  value={mergeSource}
                  onChange={(e) => setMergeSource(e.target.value)}
                >
                  {serviceIds.map((id) => (
                    <option key={id} value={id}>{id}</option>
                  ))}
                </select>
                <span style={{ alignSelf: 'center' }}>→</span>
                <select
                  className="select-sm"
                  style={{ flex: 1 }}
                  value={mergeTarget}
                  onChange={(e) => setMergeTarget(e.target.value)}
                >
                  {serviceIds.map((id) => (
                    <option key={id} value={id}>{id}</option>
                  ))}
                </select>
              </div>
              <button
                className="btn btn-primary btn-xs"
                onClick={handleSimulateMerge}
                disabled={!!busyMsg || serviceIds.length < 2}
              >
                <GitMerge size={12} /> Simulate Merge
              </button>
            </div>

            <hr style={{ borderColor: '#1e293b', width: '100%', margin: '2px 0' }} />

            <div className="form-row">
              <label>Move Class / Create New Service</label>
              <select
                className="select-sm"
                value={moveClassName}
                onChange={(e) => setMoveClassName(e.target.value)}
              >
                {graph.nodes.map((n) => (
                  <option key={n.full_name} value={n.name}>
                    {n.name} ({n.layer})
                  </option>
                ))}
              </select>
              <input
                className="input-sm"
                value={moveTargetSvc}
                onChange={(e) => setMoveTargetSvc(e.target.value)}
                placeholder="Target service (e.g. ms-1, ms-4, infrastructure)"
              />
              <button
                className="btn btn-xs"
                onClick={handleSimulateMove}
                disabled={!!busyMsg}
              >
                <ArrowRightLeft size={12} /> Simulate Move
              </button>
            </div>
          </div>

          <div className="section-card">
            <h2 className="section-title">
              <span>Candidate Services ({activePlan?.microservices?.length || 0})</span>
            </h2>

            {(activePlan?.microservices || []).map((svc) => {
              const color = getClusterColor(svc.service_id, serviceIds);
              const ai = svc.ai_profile || aiProfileByService[svc.service_id];
              const readiness = ai?.extraction_readiness;

              return (
                <div
                  key={svc.service_id}
                  className="service-card"
                  style={{ borderLeftColor: color }}
                >
                  <div className="service-header">
                    <span className="service-name">
                      {ai?.ddd_name || svc.suggested_name}
                    </span>
                    <span className="chip">{svc.service_id}</span>
                  </div>

                  <div className="service-meta">
                    <span>Cohesion: <strong>{svc.metrics.cohesion}</strong></span>
                    <span>Classes: <strong>{svc.class_count}</strong></span>
                    {readiness && (
                      <span
                        className={`chip ${
                          readiness === 'READY'
                            ? 'chip-ready'
                            : readiness === 'HIGH_RISK'
                            ? 'chip-high'
                            : 'chip-med'
                        }`}
                      >
                        {readiness}
                      </span>
                    )}
                  </div>

                  {svc.tables_owned?.length > 0 && (
                    <div className="service-meta">
                      <span>Tables: {svc.tables_owned.join(', ')}</span>
                    </div>
                  )}

                  <div className="class-list">
                    {(svc.classes || []).map((cls) => (
                      <div
                        key={cls.full_name}
                        className="class-row"
                        onClick={() => setMoveClassName(cls.name)}
                        title="Click to select this class in the Move simulator"
                      >
                        <span>{cls.name}</span>
                        <span className="muted" style={{ fontSize: 10 }}>{cls.layer}</span>
                      </div>
                    ))}
                  </div>

                  <div className="btn-row" style={{ marginTop: 4 }}>
                    <button
                      className="btn btn-xs"
                      onClick={() =>
                        handleQuickDecision(
                          'CONFIRM',
                          `${svc.service_id} (${ai?.ddd_name || svc.suggested_name})`,
                          `Confirmed boundary with cohesion ${svc.metrics.cohesion}`
                        )
                      }
                    >
                      <CheckCircle2 size={11} color="#34d399" /> Confirm
                    </button>
                    <button
                      className="btn btn-xs"
                      onClick={() =>
                        handleQuickDecision(
                          'REJECT',
                          `${svc.service_id} (${ai?.ddd_name || svc.suggested_name})`,
                          `Rejected candidate service due to coupling/risks`
                        )
                      }
                    >
                      <XCircle size={11} color="#fb7185" /> Reject
                    </button>
                  </div>
                </div>
              );
            })}

            {activePlan && (
              <div className="service-meta" style={{ paddingTop: 4 }}>
                <div>
                  <strong>Shared Kernel:</strong> {(activePlan.shared_kernel || []).join(', ') || 'None'}
                </div>
                <div>
                  <strong>Infrastructure:</strong> {(activePlan.infrastructure || []).join(', ') || 'None'}
                </div>
              </div>
            )}
          </div>
        </aside>

        {/* CENTER PANEL: Interactive React Flow Dependency Graph */}
        <main className="canvas-wrap">
          <div className="canvas-overlay">
            <button
              className="btn btn-xs"
              onClick={() => setShowSystemNodes((v) => !v)}
            >
              {showSystemNodes ? <EyeOff size={12} /> : <Eye size={12} />}
              {showSystemNodes ? 'Hide Shared/Infra' : 'Show Shared/Infra'}
            </button>
          </div>

          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeClick={(_, node) => {
              if (node?.data?.rawNode?.name) {
                setMoveClassName(node.data.rawNode.name);
              }
            }}
            fitView
            colorMode="dark"
          >
            <Background color="#1e293b" gap={20} />
            <Controls />
            <MiniMap
              nodeColor={(n) => n.style?.border?.split(' ').pop() || '#38bdf8'}
              style={{ background: '#0f172a', border: '1px solid #1e293b' }}
            />
          </ReactFlow>
        </main>

        {/* RIGHT PANEL: Impact / AI & Risks / Decision History */}
        <aside className="panel panel-right">
          <div className="tabs">
            <button
              className={`tab-btn ${rightTab === 'impact' ? 'active' : ''}`}
              onClick={() => setRightTab('impact')}
            >
              <AlertTriangle size={13} /> Impact
            </button>
            <button
              className={`tab-btn ${rightTab === 'ai' ? 'active' : ''}`}
              onClick={() => setRightTab('ai')}
            >
              <ShieldAlert size={13} /> AI & Risks
            </button>
            <button
              className={`tab-btn ${rightTab === 'decisions' ? 'active' : ''}`}
              onClick={() => setRightTab('decisions')}
            >
              <History size={13} /> Decisions ({decisions.length})
            </button>
          </div>

          <div className="tab-body">
            {/* TAB 1: BEFORE VS AFTER IMPACT */}
            {rightTab === 'impact' && (
              <>
                {!simulation ? (
                  <div className="section-card">
                    <p className="muted" style={{ margin: 0 }}>
                      Use <strong>What-If Simulator</strong> on the left to test merging services (e.g.{' '}
                      <code>ms-3 → ms-1</code>) or moving a class (e.g. <code>VisitController → ms-4</code>)
                      and see the exact <strong>Before vs. After</strong> architectural verdict here.
                    </p>
                  </div>
                ) : (
                  <>
                    <div className={`verdict-box verdict-${simulation.impact.verdict}`}>
                      <div className="verdict-title">
                        Verdict: {simulation.impact.verdict}
                      </div>
                      <ul style={{ margin: '6px 0 0 16px', padding: 0, fontSize: 12 }}>
                        {simulation.impact.reasons.map((r, i) => (
                          <li key={i}>{r}</li>
                        ))}
                      </ul>
                    </div>

                    <div className="section-card">
                      <h3 className="section-title">Before vs. After Metrics</h3>
                      <table className="delta-table">
                        <thead>
                          <tr>
                            <th>Metric</th>
                            <th>Before</th>
                            <th>After</th>
                            <th>Delta</th>
                          </tr>
                        </thead>
                        <tbody>
                          {[
                            ['Avg Cohesion', 'avg_cohesion', true],
                            ['Cross Edges', 'cross_service_edges', false],
                            ['Cycles', 'circular_dependency_count', false],
                            ['HIGH Risks', 'high_risk_count', false],
                            ['Total Risks', 'risk_count', false],
                            ['Modularity Q', 'modularity', true],
                            ['Services', 'service_count', null],
                          ].map(([label, key, higherIsBetter]) => {
                            const b = simulation.before_metrics[key];
                            const a = simulation.after_metrics[key];
                            const d = simulation.impact.delta[key];
                            let color = '#94a3b8';
                            if (d !== 0 && higherIsBetter !== null) {
                              const improved = higherIsBetter ? d > 0 : d < 0;
                              color = improved ? '#34d399' : '#fb7185';
                            }
                            return (
                              <tr key={key}>
                                <td>{label}</td>
                                <td>{b}</td>
                                <td><strong>{a}</strong></td>
                                <td style={{ color, fontWeight: 700 }}>
                                  {d > 0 ? `+${d}` : d}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>

                      <div className="form-row" style={{ marginTop: 6 }}>
                        <label>Architect Note (optional)</label>
                        <textarea
                          className="textarea-sm"
                          placeholder="Why are you applying this change?"
                          value={decisionComment}
                          onChange={(e) => setDecisionComment(e.target.value)}
                        />
                      </div>

                      <div className="btn-row">
                        <button
                          className="btn btn-success"
                          onClick={handleApplySimulation}
                          disabled={!!busyMsg}
                        >
                          <Check size={13} /> Apply to Neo4j & Log
                        </button>
                        <button
                          className="btn"
                          onClick={() => {
                            setSimulation(null);
                            setPendingSimPayload(null);
                          }}
                        >
                          Discard
                        </button>
                      </div>
                    </div>
                  </>
                )}
              </>
            )}

            {/* TAB 2: AI DDD ADVISOR & MIGRATION RISKS */}
            {rightTab === 'ai' && (
              <>
                {aiResult ? (
                  <div className="section-card">
                    <h3 className="section-title">
                      <span>Local AI Summary ({aiResult.llm_model})</span>
                      <Sparkles size={13} color="#a78bfa" />
                    </h3>
                    <p style={{ margin: 0, fontSize: 12, lineHeight: 1.5 }}>
                      {aiResult.ai_summary?.executive_summary}
                    </p>
                    <div style={{ fontSize: 11, color: '#94a3b8' }}>
                      <strong>Extraction Order:</strong>{' '}
                      {(aiResult.ai_summary?.recommended_extraction_order || []).join(' → ')}
                    </div>
                  </div>
                ) : (
                  <div className="section-card">
                    <p className="muted" style={{ margin: 0 }}>
                      Click <strong>Local AI (Ollama)</strong> in the top bar to generate DDD Bounded Context names and an extraction roadmap on your RTX 2050.
                    </p>
                  </div>
                )}

                <div className="section-card">
                  <h3 className="section-title">
                    <span>Detected Risks ({activePlan?.risks?.length || 0})</span>
                  </h3>
                  {!activePlan?.risks?.length ? (
                    <div style={{ fontSize: 12, color: '#34d399' }}>
                      ✅ Zero migration risks detected for this partition!
                    </div>
                  ) : (
                    activePlan.risks.map((r, i) => (
                      <div key={i} className={`risk-card ${r.severity}`}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                          <strong>{r.type}</strong>
                          <span className={`chip ${r.severity === 'HIGH' ? 'chip-high' : 'chip-med'}`}>
                            {r.severity}
                          </span>
                        </div>
                        <div style={{ color: '#cbd5e1' }}>{r.description}</div>
                        <div className="risk-pattern">Pattern: {r.recommended_pattern}</div>
                      </div>
                    ))
                  )}
                </div>

                {aiResult?.microservices?.length > 0 && (
                  <div className="section-card">
                    <h3 className="section-title">DDD Service Profiles</h3>
                    {aiResult.microservices.map((svc) => (
                      <div key={svc.service_id} className="decision-item">
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <strong>{svc.ai_profile?.ddd_name || svc.suggested_name}</strong>
                          <span className="chip">{svc.ai_profile?.bounded_context}</span>
                        </div>
                        <div className="muted">{svc.ai_profile?.business_responsibility}</div>
                        <ul style={{ margin: '4px 0 0 16px', padding: 0 }}>
                          {(svc.ai_profile?.recommended_actions || []).map((act, idx) => (
                            <li key={idx} style={{ marginBottom: 3 }}>{act}</li>
                          ))}
                        </ul>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}

            {/* TAB 3: ARCHITECT DECISION HISTORY */}
            {rightTab === 'decisions' && (
              <>
                <div className="section-card">
                  <h3 className="section-title">Approve / Record Decision</h3>
                  <div className="form-row">
                    <label>Author</label>
                    <input
                      className="input-sm"
                      value={author}
                      onChange={(e) => setAuthor(e.target.value)}
                    />
                  </div>
                  <div className="form-row">
                    <label>Rationale / Comment</label>
                    <textarea
                      className="textarea-sm"
                      value={decisionComment}
                      onChange={(e) => setDecisionComment(e.target.value)}
                      placeholder="Document why this target architecture is approved..."
                    />
                  </div>
                  <button
                    className="btn btn-success"
                    onClick={() =>
                      handleQuickDecision(
                        'APPROVE_TARGET',
                        `${projectId} (${metrics?.service_count || 0} services, ${metrics?.risk_count || 0} risks)`,
                        decisionComment || 'Target microservice decomposition approved by architect.'
                      )
                    }
                  >
                    <CheckCircle2 size={13} /> Approve Target Architecture
                  </button>
                </div>

                <div className="section-card">
                  <h3 className="section-title">Audit History ({decisions.length})</h3>
                  {!decisions.length ? (
                    <p className="muted" style={{ margin: 0 }}>
                      No decisions recorded yet. Confirm a service, apply a simulation, or approve the target architecture.
                    </p>
                  ) : (
                    decisions.map((d) => (
                      <div key={d.decision_id} className="decision-item">
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <strong style={{ color: '#38bdf8' }}>{d.action}</strong>
                          <span className="chip">{d.impact_verdict}</span>
                        </div>
                        <div><strong>Target:</strong> {d.target}</div>
                        {d.comment && <div className="muted">{d.comment}</div>}
                        <div className="muted" style={{ fontSize: 10 }}>
                          By {d.author} · {new Date(d.created_at).toLocaleString()}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}