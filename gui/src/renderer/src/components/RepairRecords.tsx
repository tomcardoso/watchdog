// The Repair button beside an investigation whose record files can't be read (D452): puts back the
// last good version from its history. Shown by both lists of what "Check investigations" finds.

import { Wrench } from 'lucide-react'
import { useState } from 'react'
import type { DoctorIssue } from '@shared/api'
import { startJob, waitForJob } from '@renderer/lib/jobs'
import { errorMessage, invalidate } from '@renderer/lib/rpc'
import { toast } from '@renderer/lib/store'
import { Button } from './ui'

export function RepairRecords({ issue }: { issue: DoctorIssue }) {
  const [busy, setBusy] = useState(false)
  if (issue.kind !== 'damaged_records') return null
  const repair = async () => {
    setBusy(true)
    try {
      const job = await waitForJob((await startJob('repair-records', {}, `Repair ${issue.name}`, 'repair-records', issue.path)).id)
      const r = job.result as { restored?: unknown[]; unrepaired?: string[] } | null | undefined
      if (job.state !== 'done') toast({ kind: 'error', title: 'Could not repair the records', body: 'Activity → Jobs shows the run’s output, with the reason.' })
      else if (r?.unrepaired?.length) toast({ kind: 'error', title: 'Some records could not be repaired', body: `No good version of ${r.unrepaired.join(', ')} is in the history. Restore the file from a backup of the investigation’s folder.` })
      else toast({ kind: 'success', title: 'Records repaired', body: 'The damaged file was kept in the investigation’s .watchdog/damaged folder.' })
      invalidate()
    } catch (e) {
      toast({ kind: 'error', title: 'Could not repair the records', body: errorMessage(e) })
    } finally {
      setBusy(false)
    }
  }
  return <Button size="sm" icon={Wrench} loading={busy} onClick={() => void repair()} style={{ marginTop: 8 }}>Repair</Button>
}
