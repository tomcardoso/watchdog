// Something Claude writes because the reporter asked, between runs: the story so far (D509) or an
// entity's summary (D510). A button, then what it would cost and what could stop it, then the job.

import { RefreshCw } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import type { Job } from '@shared/api'
import { BillingNote, billingBlocked } from '@renderer/components/BillingNote'
import { EngineWait } from '@renderer/components/EngineWait'
import { Button, Callout, Modal, Skeleton } from '@renderer/components/ui'
import { costText } from '@renderer/lib/cost'
import { useEngineGate } from '@renderer/lib/engine'
import { fmtCost } from '@renderer/lib/format'
import { useJobRunningIn } from '@renderer/lib/jobs'
import { errorMessage, useRpc, type RpcFailure } from '@renderer/lib/rpc'
import { toast, useApp, useVault } from '@renderer/lib/store'

export function WriteNow({ label, title, verb, variant, estimate, params, start, children }: {
  label: string
  title: string
  verb: string
  variant?: 'ghost'
  estimate: 'story.estimate' | 'entity.summaryEstimate'
  params: { vault: string; id: string } | { vault: string }
  start: () => Promise<Job>
  children: ReactNode
}) {
  const vault = useVault()
  const engine = useEngineGate()
  const running = useJobRunningIn(vault)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const q = useRpc(estimate, open ? params : null)
  const e = q.data
  const blocked = !e || e.busy || !e.auth.ok || !engine.ready || !!billingBlocked(e.billing)
  const go = async () => {
    setBusy(true)
    try {
      useApp.getState().upsertJob(await start())
      setOpen(false)
    } catch (err) {
      toast({ kind: 'error', title: 'Could not start writing', body: errorMessage(err) })
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Button size="sm" icon={RefreshCw} variant={variant} disabled={!!running} onClick={() => setOpen(true)}>{label}</Button>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title={title}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={busy} disabled={blocked} onClick={() => void go()}>
              {e && !e.sample && !e.subscription && e.cost_high !== null ? (e.cost_high < 0.01 ? `${verb}, under one cent` : `${verb}, up to about ${fmtCost(e.cost_high)}`) : verb}
            </Button>
          </>
        }
      >
        <div className="col" style={{ gap: 14 }}>
          <p className="muted" style={{ margin: 0 }}>
            {children}
          </p>
          <EngineWait />
          {q.isError && (
            (q.error as RpcFailure).code === 'sample'
              ? <Callout title="Not in the sample">{errorMessage(q.error)}</Callout>
              : <Callout tone="danger" title="Could not work out the estimate">{errorMessage(q.error)}</Callout>
          )}
          {!e && !q.isError && <Skeleton w="60%" />}
          {e && (
            <>
              <div className="col" style={{ gap: 4 }}>
                <div className="eyebrow">Estimated cost</div>
                <div>{costText(e)}</div>
                {!e.sample && <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>Model: {e.model.name}, the writing model in Settings.</div>}
              </div>
              <BillingNote billing={e.billing} onSettings={() => setOpen(false)} />
              {e.busy && <Callout tone="warning" title="Documents are being added">Do this when that has finished.</Callout>}
              {!e.auth.ok && <Callout tone="danger" title="This cannot start">{e.auth.reason ?? 'The model’s provider is not set up.'} Fix it under Settings, then try again.</Callout>}
            </>
          )}
        </div>
      </Modal>
    </>
  )
}
