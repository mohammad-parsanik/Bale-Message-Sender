import { useEffect, useRef, useState } from 'react'
import {
  api,
  ApiError,
  type AttachmentUpload,
  type ExcelUpload,
  type RecipientList,
  type ResultRow,
  type Run,
  type RunEvent,
  type SendResult,
} from './api'

type ColumnType = 'ignore' | 'phone' | 'field'

interface UploadedFile extends ExcelUpload {
  colTypes: Record<string, ColumnType>
}

function guessColumnType(name: string): ColumnType {
  const lowered = name.toLowerCase()
  if (['phone', 'mobile', 'tel', 'شماره تماس', 'شماره همراه', 'موبایل'].some((t) => lowered.includes(t) || name.includes(t))) {
    return 'phone'
  }
  return 'ignore'
}

function FileUploadStep({
  files,
  setFiles,
  onListCreated,
}: {
  files: UploadedFile[]
  setFiles: (f: UploadedFile[]) => void
  onListCreated: (list: RecipientList) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const addFiles = async (fileList: FileList) => {
    setBusy(true)
    setError(null)
    try {
      for (const file of Array.from(fileList)) {
        const uploaded = await api.uploadExcel(file)
        const colTypes: Record<string, ColumnType> = {}
        for (const col of uploaded.columns) colTypes[col.name] = guessColumnType(col.name)
        setFiles([...files, { ...uploaded, colTypes }])
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Upload failed')
    } finally {
      setBusy(false)
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  const setColType = (fileIdx: number, column: string, type: ColumnType) => {
    const next = [...files]
    next[fileIdx] = { ...next[fileIdx], colTypes: { ...next[fileIdx].colTypes, [column]: type } }
    setFiles(next)
  }

  const removeFile = (fileIdx: number) => {
    setFiles(files.filter((_, i) => i !== fileIdx))
  }

  const canBuild = files.length > 0 && files.every((f) => Object.values(f.colTypes).includes('phone'))

  const buildList = async () => {
    setBusy(true)
    setError(null)
    try {
      const sources = files.map((f) => ({
        asset_id: f.asset_id,
        phone_columns: Object.entries(f.colTypes).filter(([, t]) => t === 'phone').map(([n]) => n),
        field_columns: Object.entries(f.colTypes).filter(([, t]) => t === 'field').map(([n]) => n),
      }))
      const name = files.map((f) => f.filename).join(' + ')
      const list = await api.createList(name, sources)
      onListCreated(list)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not build the list')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel">
      <h2>1. Recipients</h2>
      <p className="hint">
        Upload one or more spreadsheets. They're merged and deduplicated into one list. Tag each
        column as a phone number, a template field ($name, usable in the message), or ignore it.
      </p>
      <input
        ref={inputRef}
        type="file"
        accept=".xlsx,.xls"
        multiple
        onChange={(e) => e.target.files && addFiles(e.target.files)}
        disabled={busy}
      />
      {files.map((file, fileIdx) => (
        <div className="upload-file" key={file.asset_id}>
          <div className="upload-file-header">
            <strong>{file.filename}</strong> <span className="hint">{file.row_count} rows</span>
            <button onClick={() => removeFile(fileIdx)}>remove</button>
          </div>
          <table className="columns-table">
            <thead>
              <tr>
                <th>Column</th>
                <th>Sample</th>
                <th>Type</th>
              </tr>
            </thead>
            <tbody>
              {file.columns.map((col) => (
                <tr key={col.name}>
                  <td>{col.name}</td>
                  <td className="hint">{col.samples.join(', ')}</td>
                  <td>
                    <select
                      value={file.colTypes[col.name]}
                      onChange={(e) => setColType(fileIdx, col.name, e.target.value as ColumnType)}
                    >
                      <option value="ignore">Ignore</option>
                      <option value="phone">Phone number</option>
                      <option value="field">Template field ($name)</option>
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {error && <p className="error">{error}</p>}
      {files.length > 0 && (
        <button onClick={buildList} disabled={!canBuild || busy}>
          {busy ? 'Building…' : 'Build recipient list'}
        </button>
      )}
      {files.length > 0 && !canBuild && (
        <p className="hint">Every uploaded file needs at least one column tagged as Phone number.</p>
      )}
    </section>
  )
}

function ListPreview({ list }: { list: RecipientList }) {
  return (
    <section className="panel">
      <h2>List ready: {list.name}</h2>
      <p>{list.row_count} recipients.</p>
      {list.warnings.length > 0 && (
        <details>
          <summary>{list.warnings.length} warnings (dropped or duplicate rows)</summary>
          <ul>
            {list.warnings.slice(0, 50).map((w, i) => (
              <li key={i} className="hint">
                {w}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

function ComposeStep({
  list,
  onRunCreated,
}: {
  list: RecipientList
  onRunCreated: (run: Run) => void
}) {
  const [text, setText] = useState('')
  const [attachment, setAttachment] = useState<AttachmentUpload | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const uploadAttachment = async (file: File) => {
    setBusy(true)
    setError(null)
    try {
      setAttachment(await api.uploadAttachment(file))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Upload failed')
    } finally {
      setBusy(false)
    }
  }

  const create = async () => {
    setBusy(true)
    setError(null)
    try {
      const run = await api.createRun(list.id, text, attachment?.asset_id)
      onRunCreated(run)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not create the run')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel">
      <h2>2. Compose</h2>
      <textarea
        rows={5}
        placeholder="Message text. Use $columnname for per-recipient fields."
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="field-row">
        <label>
          Shared image or file (optional, same for every recipient)
          <input
            type="file"
            onChange={(e) => e.target.files?.[0] && uploadAttachment(e.target.files[0])}
            disabled={busy}
          />
        </label>
      </div>
      {attachment && <p className="hint">Attached: {attachment.filename}</p>}
      {error && <p className="error">{error}</p>}
      <button onClick={create} disabled={busy || !text.trim()}>
        {busy ? 'Working…' : 'Continue'}
      </button>
    </section>
  )
}

function RunStep({ run, setRun }: { run: Run; setRun: (r: Run) => void }) {
  const [dryResult, setDryResult] = useState<SendResult | null>(null)
  const [testResult, setTestResult] = useState<SendResult | null>(null)
  const [confirmText, setConfirmText] = useState('')
  const [events, setEvents] = useState<RunEvent[]>([])
  const [results, setResults] = useState<ResultRow[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refresh = async () => {
    const updated = await api.getRun(run.id)
    setRun(updated)
    return updated
  }

  useEffect(() => {
    if (run.status !== 'running') return
    const interval = setInterval(async () => {
      const updated = await refresh()
      const lastId = events.length ? events[events.length - 1].id : 0
      const newEvents = await api.getEvents(run.id, lastId)
      if (newEvents.length) setEvents((prev) => [...prev, ...newEvents])
      if (updated.status !== 'running') {
        clearInterval(interval)
        api.getResults(run.id).then(setResults)
      }
    }, 1000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.status, run.id])

  const runDryRun = async () => {
    setBusy(true)
    setError(null)
    try {
      setDryResult(await api.dryRun(run.id))
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Dry run failed')
    } finally {
      setBusy(false)
    }
  }

  const runTest = async () => {
    setBusy(true)
    setError(null)
    try {
      setTestResult(await api.testSend(run.id))
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Test send failed')
    } finally {
      setBusy(false)
    }
  }

  const runExecute = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.execute(run.id, Number(confirmText))
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not start the send')
    } finally {
      setBusy(false)
    }
  }

  const pendingCount = run.recipient_count - run.sent_count
  const canExecute = run.status === 'dry_run_done' || run.status === 'test_done'

  return (
    <section className="panel">
      <h2>3. Send</h2>
      <p className="hint">
        Status: <strong>{run.status}</strong> · {run.recipient_count} recipients
      </p>

      <div className="field-row">
        <button onClick={runDryRun} disabled={busy || run.status === 'running'}>
          Dry run
        </button>
        <button onClick={runTest} disabled={busy || run.status === 'draft' || run.status === 'running'}>
          Send to test numbers
        </button>
      </div>

      {dryResult && (
        <div className="hint">
          Dry run: {dryResult.sent} would send, {dryResult.skipped} skipped.
          {dryResult.preview.length > 0 && (
            <ul>
              {dryResult.preview.map((p, i) => (
                <li key={i}>{p}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {testResult && (
        <p className={testResult.failed > 0 ? 'error' : 'hint'}>
          Test send: {testResult.sent} sent, {testResult.failed} failed. Check your test phone.
        </p>
      )}

      {canExecute && run.status !== 'running' && (
        <div className="field-row">
          <label>
            Type the recipient count ({pendingCount}) to confirm the real send
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} />
          </label>
          <button onClick={runExecute} disabled={busy || Number(confirmText) !== pendingCount}>
            Send to {pendingCount} recipients
          </button>
        </div>
      )}

      {error && <p className="error">{error}</p>}

      {run.status === 'running' && (
        <div>
          <progress value={run.sent_count + run.failed_count} max={run.recipient_count} />
          <p className="hint">
            {run.sent_count} sent, {run.failed_count} failed of {run.recipient_count}
          </p>
        </div>
      )}

      {events.length > 0 && (
        <details open={run.status === 'running'}>
          <summary>Log ({events.length})</summary>
          <ul className="log">
            {events.map((e) => (
              <li key={e.id} className={e.level === 'ERROR' ? 'error' : 'hint'}>
                {e.message}
              </li>
            ))}
          </ul>
        </details>
      )}

      {(run.status === 'done' || run.status === 'failed') && (
        <div>
          <h3>Report</h3>
          <p>
            Sent {run.sent_count}, failed {run.failed_count}, skipped {run.skipped_count}.
          </p>
          {results && results.some((r) => r.status === 'failed') && (
            <details>
              <summary>Failed numbers</summary>
              <ul>
                {results
                  .filter((r) => r.status === 'failed')
                  .map((r) => (
                    <li key={r.phone} className="hint">
                      {r.phone}: {r.detail}
                    </li>
                  ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </section>
  )
}

export default function Campaign() {
  const [files, setFiles] = useState<UploadedFile[]>([])
  const [list, setList] = useState<RecipientList | null>(null)
  const [run, setRun] = useState<Run | null>(null)

  return (
    <div className="campaign">
      <FileUploadStep files={files} setFiles={setFiles} onListCreated={setList} />
      {list && !run && <ListPreview list={list} />}
      {list && !run && <ComposeStep list={list} onRunCreated={setRun} />}
      {run && <RunStep run={run} setRun={setRun} />}
    </div>
  )
}
