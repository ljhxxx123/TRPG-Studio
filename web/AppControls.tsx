import {useRef, useState} from "react";
import {Power, RotateCw} from "lucide-react";

type Action = "restart" | "shutdown";
type Phase = "confirm" | "submitting" | "restarting" | "waiting" | "finished";

const actions = {
  restart: {label: "重启程序", description: "重启本地服务，服务恢复后页面会自动刷新。"},
  shutdown: {label: "退出程序", description: "停止本地服务并结束当前会话。"},
};

async function waitForRestart(generation: string, signal: AbortSignal, onSlow: () => void) {
  const slowAfter = Date.now() + 30_000;
  while (!signal.aborted) {
    const slow = Date.now() >= slowAfter;
    if (slow) onSlow();
    await new Promise(resolve => window.setTimeout(resolve, slow ? 3_000 : 750));
    if (signal.aborted) break;
    try {
      const response = await fetch("/api/app/status", {
        cache: "no-store",
        signal: AbortSignal.timeout(2_000),
      });
      if (!response.ok) continue;
      const status = await response.json();
      if (typeof status.generation === "string" && status.generation &&
          status.generation !== generation && status.action === null) return true;
    } catch {
      // The service is briefly unavailable while it restarts.
    }
  }
  return false;
}

export default function AppControls({hasPendingWork, hasDraft}: {hasPendingWork: boolean; hasDraft: boolean}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const progress = useRef<HTMLParagraphElement>(null);
  const [action, setAction] = useState<Action>("restart");
  const [phase, setPhase] = useState<Phase>("confirm");
  const [error, setError] = useState("");
  const restartProbe = useRef<AbortController>(null);
  const {label, description} = actions[action];

  function open(next: Action) {
    restartProbe.current?.abort();
    setAction(next);
    setPhase("confirm");
    setError("");
    dialog.current?.showModal();
    cancel.current?.focus();
  }

  async function reconnect(generation: string) {
    const probe = new AbortController();
    restartProbe.current = probe;
    setPhase("restarting");
    if (await waitForRestart(generation, probe.signal, () => setPhase("waiting")) && !probe.signal.aborted) {
      window.location.reload();
    }
  }

  async function submit() {
    if (phase !== "confirm") return;
    setError("");
    progress.current?.focus();
    setPhase("submitting");
    let generation: string;
    try {
      const response = await fetch(`/api/app/${action}`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: "{}",
        signal: AbortSignal.timeout(5_000),
      });
      if (response.status !== 202) {
        const problem = await response.json().catch(() => null);
        throw new Error(typeof problem?.detail === "string" ? problem.detail : `${label}请求失败（${response.status}）。`);
      }
      const receipt = await response.json();
      if (receipt.action !== action || typeof receipt.generation !== "string" || !receipt.generation) {
        throw new Error("无法确认服务的响应，请检查应用状态后再试。");
      }
      generation = receipt.generation;
    } catch (cause) {
      setError(cause instanceof Error && cause.name === "Error"
        ? cause.message
        : "无法确认服务是否收到请求，请检查应用状态后再试。");
      setPhase("confirm");
      return;
    }
    if (action === "restart") await reconnect(generation);
    else setPhase("finished");
  }

  return <>
    <button type="button" className="icon-button" title={actions.restart.label} aria-label={actions.restart.label}
      onClick={() => open("restart")}><RotateCw size={18}/></button>
    <button type="button" className="icon-button" title={actions.shutdown.label} aria-label={actions.shutdown.label}
      onClick={() => open("shutdown")}><Power size={18}/></button>
    <dialog ref={dialog} className="modal app-control-dialog" aria-labelledby="app-control-title"
      onKeyDown={event => {if (event.key === "Escape") event.stopPropagation();}}
      onCancel={event => {
        if (phase === "submitting") event.preventDefault();
        else restartProbe.current?.abort();
      }}>
      <h2 id="app-control-title">{label}</h2>
      {phase === "confirm" && <>
        <p>{description}</p>
        {hasPendingWork && <p className="app-control-warning">当前有行动或角色变更尚未完成。本次生成会中断，重新启动后可从已保存的进度重试。</p>}
        {hasDraft && <p className="app-control-warning">当前输入框中的未发送内容将丢失。</p>}
      </>}
      <p ref={progress} role="status" tabIndex={-1} className="app-control-progress">
        {phase === "submitting" && `正在提交${label}请求…`}
        {phase === "restarting" && "正在重启 TRPG Studio…"}
        {phase === "waiting" && "正在重启 TRPG Studio… 等待时间比预期长，页面会继续尝试连接。"}
        {phase === "finished" && "程序正在关闭… 若此页面仍然打开，可以关闭它。"}
      </p>
      {error && <p className="app-control-warning" role="alert">{error}</p>}
      {phase !== "submitting" && <div className="app-control-actions">
        <button type="button" ref={cancel} onClick={() => {restartProbe.current?.abort(); dialog.current?.close();}}>
          {phase === "confirm" ? "取消" : phase === "finished" ? "关闭提示" : "停止等待"}
        </button>
        {phase === "confirm" && <button type="button" className="primary" onClick={submit}>
          确认{label}
        </button>}
      </div>}
    </dialog>
  </>;
}
