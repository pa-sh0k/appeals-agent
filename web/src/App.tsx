import { useEffect, useState } from 'react'
import { RiKey2Line } from '@remixicon/react'
import { Input } from '@/components/base/input/input'
import { Toaster } from '@/components/base/toast/toast'
import { DirectionProvider } from '@/components/foundations/direction/direction'
import { getToken, setToken } from './api'
import { Appeal } from './Appeal'
import { Queue } from './Queue'

const appealFromHash = () => decodeURIComponent(location.hash.slice(1)) || null

export default function App() {
  const [appealId, setAppealId] = useState(appealFromHash)
  const [token, setActiveToken] = useState(getToken)
  const [typed, setTyped] = useState(token)

  useEffect(() => {
    const onHash = () => setAppealId(appealFromHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const open = (id: string | null) => {
    location.hash = id ? encodeURIComponent(id) : ''
  }

  const applyToken = () => {
    setToken(typed.trim())
    setActiveToken(typed.trim())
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
            <label className="flex items-center gap-2 text-body-regular text-text-secondary">
              Токен оператора
              <Input
                size="small"
                className="w-48"
                aria-label="Токен оператора"
                leadingIcon={RiKey2Line}
                value={typed}
                onChange={setTyped}
                onBlur={applyToken}
                onKeyDown={(event) => event.key === 'Enter' && applyToken()}
              />
            </label>
          </div>
        </header>
        {/* A new token starts the screens again, so they load their data with it. */}
        <main key={token} className="mx-auto flex max-w-[1400px] flex-col gap-5 px-6 py-6">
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
