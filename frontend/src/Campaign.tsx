import { useEffect, useRef, useState } from 'react'
import {
  api,
  ApiError,
  type AttachmentUpload,
  type BundleUpload,
  type ErrorGroup,
  type ExcelUpload,
  type ListSummary,
  type RecipientList,
  type ResultRow,
  type Run,
  type RunEvent,
  type SendResult,
} from './api'

type ColumnType = 'ignore' | 'phone' | 'field' | 'attachment'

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

function ReuseListPanel({ onListChosen }: { onListChosen: (list: RecipientList) => void }) {
  const [lists, setLists] = useState<ListSummary[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.listLists().then(setLists).catch(() => setLists([]))
  }, [])

  if (lists.length === 0) return null

  const choose = async (id: number) => {
    setBusy(true)
    setError(null)
    try {
      onListChosen(await api.getList(id))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load that list')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel">
      <h2>Or reuse a previous list</h2>
      <ul>
        {lists.slice(0, 8).map((l) => (
          <li key={l.id}>
            {l.name} — {l.row_count} recipients{l.mode === 'specialized' ? ' · specialized' : ''}{' '}
            <button onClick={() => choose(l.id)} disabled={busy}>
              Use this list
            </button>
          </li>
        ))}
      </ul>
      {error && <p className="error">{error}</p>}
    </section>
  )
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
      const columnsOfType = (f: UploadedFile, type: ColumnType) =>
        Object.entries(f.colTypes)
          .filter(([, t]) => t === type)
          .map(([n]) => n)
      const sources = files.map((f) => ({
        asset_id: f.asset_id,
        phone_columns: columnsOfType(f, 'phone'),
        field_columns: columnsOfType(f, 'field'),
        attachment_columns: columnsOfType(f, 'attachment'),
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
        Upload one or more spreadsheets. Tag each column as a phone number, a template field
        ($name, usable in the message), a per-recipient attachment filename, or ignore it. Tagging
        any column as an attachment switches this list to specialized mode — numbers are then kept
        even if they repeat, since each row can carry its own file.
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
                      <option value="attachment">Attachment filename (image/file)</option>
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
      <p>
        {list.row_count} recipients
        {list.mode === 'specialized' && (
          <>
            {' '}
            · specialized mode, attachment columns:{' '}
            {list.attachment_columns.join(', ')}
          </>
        )}
        .
      </p>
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

type AttachmentMode = 'none' | 'shared' | 'specialized'

function ComposeStep({
  list,
  onRunCreated,
}: {
  list: RecipientList
  onRunCreated: (run: Run) => void
}) {
  const [text, setText] = useState('')
  const [attachmentMode, setAttachmentMode] = useState<AttachmentMode>(
    list.mode === 'specialized' ? 'specialized' : 'none'
  )
  const [attachmentColumn, setAttachmentColumn] = useState(list.attachment_columns[0] ?? '')
  const [sharedAttachment, setSharedAttachment] = useState<AttachmentUpload | null>(null)
  const [bundle, setBundle] = useState<BundleUpload | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const uploadShared = async (file: File) => {
    setBusy(true)
    setError(null)
    try {
      setSharedAttachment(await api.uploadAttachment(file))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Upload failed')
    } finally {
      setBusy(false)
    }
  }

  const uploadBundleFile = async (file: File) => {
    setBusy(true)
    setError(null)
    try {
      setBundle(await api.uploadBundle(file))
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
      const attachment =
        attachmentMode === 'shared' && sharedAttachment
          ? { attachment_asset_id: sharedAttachment.asset_id }
          : attachmentMode === 'specialized' && bundle
            ? { attachment_column: attachmentColumn, bundle_asset_id: bundle.asset_id }
            : {}
      const run = await api.createRun(list.id, text, attachment)
      onRunCreated(run)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not create the run')
    } finally {
      setBusy(false)
    }
  }

  const canContinue =
    text.trim().length > 0 && (attachmentMode !== 'specialized' || (attachmentColumn && bundle))

  return (
    <section className="panel">
      <h2>2. Compose</h2>
      <textarea
        rows={5}
        placeholder="Message text. Use $columnname for per-recipient fields."
        value={text}
        onChange={(e) => setText(e.target.value)}
      />

      {list.attachment_columns.length > 0 && (
        <div className="field-row">
          <label>
            Attachment
            <select
              value={attachmentMode}
              onChange={(e) => setAttachmentMode(e.target.value as AttachmentMode)}
            >
              <option value="none">No attachment</option>
              <option value="shared">Same file for everyone</option>
              <option value="specialized">Per-recipient file from a column</option>
            </select>
          </label>
        </div>
      )}

      {attachmentMode === 'specialized' && (
        <div className="field-row">
          <label>
            Column holding the filename
            <select value={attachmentColumn} onChange={(e) => setAttachmentColumn(e.target.value)}>
              {list.attachment_columns.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </label>
          <label>
            Bundle (.zip; filenames must match the column's values)
            <input
              type="file"
              accept=".zip,.rar"
              onChange={(e) => e.target.files?.[0] && uploadBundleFile(e.target.files[0])}
              disabled={busy}
            />
          </label>
        </div>
      )}
      {attachmentMode === 'specialized' && bundle && (
        <p className="hint">
          {bundle.filename}: {bundle.file_count} files.
        </p>
      )}

      {attachmentMode === 'shared' && (
        <div className="field-row">
          <label>
            Shared image or file
            <input
              type="file"
              onChange={(e) => e.target.files?.[0] && uploadShared(e.target.files[0])}
              disabled={busy}
            />
          </label>
        </div>
      )}
      {attachmentMode === 'shared' && sharedAttachment && (
        <p className="hint">Attached: {sharedAttachment.filename}</p>
      )}

      {error && <p className="error">{error}</p>}
      <button onClick={create} disabled={busy || !canContinue}>
        {busy ? 'Working…' : 'Continue'}
      </button>
    </section>
  )
}

function RetrySection({ run, onRetried }: { run: Run; onRetried: (r: Run) => void }) {
  const [groups, setGroups] = useState<ErrorGroup[] | null>(null)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.getErrorSummary(run.id).then((loaded) => {
      setGroups(loaded)
      setSelected(new Set(loaded.filter((g) => !g.default_skip && g.code != null).map((g) => g.code!)))
    })
  }, [run.id])

  if (!groups || groups.length === 0) return null

  const toggle = (code: number) => {
    const next = new Set(selected)
    if (next.has(code)) next.delete(code)
    else next.add(code)
    setSelected(next)
  }

  const retryCount = groups
    .filter((g) => g.code != null && selected.has(g.code))
    .reduce((sum, g) => sum + g.count, 0)

  const doRetry = async () => {
    setBusy(true)
    setError(null)
    try {
      onRetried(await api.retry(run.id, Array.from(selected)))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not start the retry')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <h3>Retry failed numbers</h3>
      <ul>
        {groups.map((g) => (
          <li key={g.code ?? 'unknown'}>
            <label>
              <input
                type="checkbox"
                checked={g.code != null && selected.has(g.code)}
                disabled={g.code == null}
                onChange={() => g.code != null && toggle(g.code)}
              />{' '}
              {g.description ?? 'unknown error'} (code {g.code ?? '?'}) — {g.count}
            </label>
          </li>
        ))}
      </ul>
      {error && <p className="error">{error}</p>}
      <button onClick={doRetry} disabled={busy || retryCount === 0}>
        {busy ? 'Starting…' : `Retry ${retryCount} recipients`}
      </button>
    </div>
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

  // Kept in a ref, not read off `events`: the interval callback closes over the
  // render that started it, so a state read here would stay at the first
  // value, ask for everything since id 0 every second, and append the whole
  // log again on every tick. RunStep is keyed by run.id, so this remounts
  // (and resets) with the run.
  const lastEventId = useRef(0)

  useEffect(() => {
    if (run.status !== 'running') return
    const interval = setInterval(async () => {
      const updated = await refresh()
      const newEvents = await api.getEvents(run.id, lastEventId.current)
      if (newEvents.length) {
        lastEventId.current = newEvents[newEvents.length - 1].id
        setEvents((prev) => [...prev, ...newEvents])
      }
      if (updated.status !== 'running') clearInterval(interval)
    }, 1000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.status, run.id])

  // Load the results whenever the run is finished and we don't have them yet —
  // covers both the live running→done transition and re-viewing a done run.
  useEffect(() => {
    if ((run.status === 'done' || run.status === 'failed') && results === null) {
      api.getResults(run.id).then(setResults)
    }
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

  // Served by the API rather than derived here: a number listed more than
  // once owes one message per occurrence, so this is not recipient_count minus
  // sent_count. The execute endpoint checks against the very same value.
  const pendingCount = run.pending_count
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
            <>
              {dryResult.sent > dryResult.preview.length && (
                <div>Preview of the first {dryResult.preview.length}:</div>
              )}
              <ul>
                {dryResult.preview.map((p, i) => (
                  <li key={i}>{p}</li>
                ))}
              </ul>
            </>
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
            Type the message count ({pendingCount}) to confirm the real send
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} />
          </label>
          <button onClick={runExecute} disabled={busy || Number(confirmText) !== pendingCount}>
            Send {pendingCount} messages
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
          <p className="field-row">
            <a href={api.reportUrl(run.id, 'xlsx')}>Download report (.xlsx)</a>
            <a href={api.reportUrl(run.id, 'csv')}>.csv</a>
            <a href={api.logUrl(run.id)}>Download log (.txt)</a>
          </p>
          {results && results.some((r) => r.status === 'failed') && (
            <details>
              <summary>
                Failed numbers ({results.filter((r) => r.status === 'failed').length})
              </summary>
              <ul>
                {results
                  .filter((r) => r.status === 'failed')
                  .map((r) => (
                    <li key={r.phone} className="hint">
                      {r.phone}: {r.error_description ?? r.detail}
                    </li>
                  ))}
              </ul>
            </details>
          )}
          <RetrySection run={run} onRetried={setRun} />
        </div>
      )}
    </section>
  )
}

export default function Campaign() {
  const [files, setFiles] = useState<UploadedFile[]>([])
  const [list, setList] = useState<RecipientList | null>(null)
  const [run, setRun] = useState<Run | null>(null)

  const startOver = () => {
    setFiles([])
    setList(null)
    setRun(null)
  }

  return (
    <div className="campaign">
      {(list || run) && (
        <button className="link-button" onClick={startOver}>
          ← Start a new campaign
        </button>
      )}
      {/* Linear flow: once a list is chosen the upload/reuse step is hidden so
          the only way back is Start over — avoids a stale "Build list" action
          silently replacing the list behind an already-created run. */}
      {!list && <FileUploadStep files={files} setFiles={setFiles} onListCreated={setList} />}
      {!list && <ReuseListPanel onListChosen={setList} />}
      {list && <ListPreview list={list} />}
      {list && !run && <ComposeStep list={list} onRunCreated={setRun} />}
      {run && <RunStep key={run.id} run={run} setRun={setRun} />}
    </div>
  )
}
