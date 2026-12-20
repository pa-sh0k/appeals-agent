import { useEffect, useState } from 'react'
import { Toaster } from '@/components/base/toast/toast'
import { DirectionProvider } from '@/components/foundations/direction/direction'
import { Appeal } from './Appeal'
import { Queue } from './Queue'

const appealFromHash = () => decodeURIComponent(location.hash.slice(1)) || null

export default function App() {
  const [appealId, setAppealId] = useState(appealFromHash)

  useEffect(() => {
    const onHash = () => setAppealId(appealFromHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const open = (id: string | null) => {
    location.hash = id ? encodeURIComponent(id) : ''
  }

  return (
    <DirectionProvider locale="ru">
      <div className="min-h-screen bg-background-full text-text-primary">
        <header className="border-b border-separator-border">
          <div className="mx-auto flex max-w-[1400px] flex-wrap items-center justify-between gap-3 px-6 py-3">
            <button type="button" className="cursor-pointer text-start" onClick={() => open(null)}>
              <p className="text-title-3-semibold text-text-primary">Обращения граждан в ФНС</p>
              <p className="text-body-regular text-text-secondary">Рабочее место оператора</p>
            </button>
          </div>
        </header>
        <main className="mx-auto flex max-w-[1400px] flex-col gap-5 px-6 py-6">
          {appealId ? (
            <Appeal key={appealId} appealId={appealId} onBack={() => open(null)} />
          ) : (
            <Queue onOpen={open} />
          )}
        </main>
      </div>
      <Toaster aria-label="Уведомления" closeLabel="Закрыть уведомление" />
    </DirectionProvider>
  )
}
