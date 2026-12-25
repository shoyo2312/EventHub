import './fonts.css'
import './styles.css'
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, type ComponentType } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, Navigate } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { retry, retryDelay } from './api/client'
import { Crashed, Layout, NotFound, RequireAuth } from './components/Layout'
import { Loading } from './components/ui'
import { report } from './lib/report'
import { getToken, subscribe } from './lib/session'
import { EventPage } from './pages/Event'
import { Home } from './pages/Home'

window.addEventListener('error', (e) => report(e.error))
window.addEventListener('unhandledrejection', (e) => report(e.reason))

const queryClient = new QueryClient({
  // A mistake of ours while loading or sending is shown as "something went wrong", and is not thrown.
  queryCache: new QueryCache({ onError: report }),
  mutationCache: new MutationCache({ onError: report }),
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry,
      retryDelay,
      // Without a network, say so at once. The default waits in silence until it is back.
      networkMode: 'always',
      refetchOnReconnect: true,
    },
    mutations: { networkMode: 'always', retryDelay },
  },
})

// However a session ends, also in another tab: nothing it saw stays for the next account.
let account = getToken()
subscribe(() => {
  const last = account
  account = getToken()
  if (last && last !== account) queryClient.removeQueries()
})

// Parts of the site that are loaded when they are first needed: a visitor who only looks at events
// does not pay for them.
const customer = () => import('./pages/customer')
const admin = () => import('./pages/admin')
const gate = () => import('./pages/Gate')

const from =
  <K extends string>(part: () => Promise<Record<K, ComponentType>>, page: K) =>
  async () => ({ Component: (await part())[page] })

const router = createBrowserRouter([
  {
    element: <Layout />,
    errorElement: <Crashed />,
    hydrateFallbackElement: <Loading />,
    children: [
      {
        // A page that fails leaves the header and the footer around it.
        errorElement: <Crashed />,
        children: [
          { path: '/', element: <Home /> },
          { path: '/events/:eventId', element: <EventPage /> },
          { path: '/login', lazy: from(customer, 'Login') },
          { path: '/register', lazy: from(customer, 'Register') },
          { path: '/forgot-password', lazy: from(customer, 'ForgotPassword') },
          // The backend's emails link to these three.
          { path: '/verify-email', lazy: from(customer, 'VerifyEmail') },
          { path: '/reset-password', lazy: from(customer, 'ResetPassword') },
          { path: '/change-email', lazy: from(customer, 'ChangeEmail') },
          { path: '/terms', lazy: from(customer, 'Terms') },
          { path: '/privacy', lazy: from(customer, 'Privacy') },
          {
            element: <RequireAuth />,
            children: [
              { path: '/events/:eventId/buy/:showId', lazy: from(customer, 'Buy') },
              { path: '/orders', lazy: from(customer, 'MyOrders') },
              { path: '/orders/:orderId', lazy: from(customer, 'OrderPage') },
              { path: '/tickets', lazy: from(customer, 'MyTickets') },
              { path: '/account', lazy: from(customer, 'Account') },
              // Loaded only by the people who work here: customers do not pay for it.
              {
                path: '/organizer',
                lazy: from(() => import('./pages/organizer/Events'), 'MyEvents'),
              },
              {
                path: '/organizer/events/:eventId',
                lazy: from(() => import('./pages/organizer/Event'), 'EditEvent'),
              },
              {
                path: '/organizer/events/:eventId/shows/new',
                lazy: from(() => import('./pages/organizer/NewShow'), 'NewShow'),
              },
              {
                path: '/organizer/events/:eventId/shows/:showId',
                lazy: from(() => import('./pages/organizer/Show'), 'ManageShow'),
              },
              {
                path: '/gate',
                lazy: from(gate, 'GateShows'),
              },
              {
                path: '/gate/:showId',
                lazy: from(gate, 'Gate'),
              },
              {
                path: '/admin',
                lazy: from(admin, 'AdminLayout'),
                children: [
                  { index: true, element: <Navigate to="/admin/events" replace /> },
                  { path: 'events', lazy: from(admin, 'Events') },
                  {
                    path: 'events/:eventId',
                    lazy: from(admin, 'EventReview'),
                  },
                  {
                    path: 'events/:eventId/shows/:showId',
                    lazy: from(admin, 'ShowAdmin'),
                  },
                  { path: 'orders', lazy: from(admin, 'Orders') },
                  {
                    path: 'orders/:orderId',
                    lazy: from(admin, 'OrderAdmin'),
                  },
                  { path: 'payments', lazy: from(admin, 'Payments') },
                  { path: 'venues', lazy: from(admin, 'Venues') },
                  { path: 'users', lazy: from(admin, 'Users') },
                  { path: 'outbox', lazy: from(admin, 'Outbox') },
                ],
              },
            ],
          },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
])

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
)

// So that "buy" opens at once, also at the moment everyone is buying. A failure here is no matter:
// it is loaded again when it is needed.
setTimeout(() => customer().catch(() => {}), 3000)
