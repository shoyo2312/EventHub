import '@fontsource/be-vietnam-pro/400.css'
import '@fontsource/be-vietnam-pro/500.css'
import '@fontsource/be-vietnam-pro/600.css'
import '@fontsource/be-vietnam-pro/700.css'
import './styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, Navigate } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { retry, retryDelay } from './api/client'
import { Crashed, Layout, NotFound, RequireAuth } from './components/Layout'
import { Loading } from './components/ui'
import { Account } from './pages/Account'
import { ForgotPassword, Login, Register } from './pages/Auth'
import { Buy } from './pages/Buy'
import { ChangeEmail, ResetPassword, VerifyEmail } from './pages/EmailLinks'
import { EventPage } from './pages/Event'
import { Home } from './pages/Home'
import { Privacy, Terms } from './pages/Legal'
import { OrderPage } from './pages/Order'
import { MyOrders, MyTickets } from './pages/Purchases'

const queryClient = new QueryClient({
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

const admin = () => import('./pages/admin')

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
          { path: '/login', element: <Login /> },
          { path: '/register', element: <Register /> },
          { path: '/forgot-password', element: <ForgotPassword /> },
          // The backend's emails link to these three.
          { path: '/verify-email', element: <VerifyEmail /> },
          { path: '/reset-password', element: <ResetPassword /> },
          { path: '/change-email', element: <ChangeEmail /> },
          { path: '/terms', element: <Terms /> },
          { path: '/privacy', element: <Privacy /> },
          {
            element: <RequireAuth />,
            children: [
              { path: '/events/:eventId/buy/:showId', element: <Buy /> },
              { path: '/orders', element: <MyOrders /> },
              { path: '/orders/:orderId', element: <OrderPage /> },
              { path: '/tickets', element: <MyTickets /> },
              { path: '/account', element: <Account /> },
              // Loaded only by the people who work here: customers do not pay for it.
              {
                path: '/organizer',
                lazy: async () => ({ Component: (await import('./pages/organizer/Events')).MyEvents }),
              },
              {
                path: '/organizer/events/:eventId',
                lazy: async () => ({ Component: (await import('./pages/organizer/Event')).EditEvent }),
              },
              {
                path: '/organizer/events/:eventId/shows/new',
                lazy: async () => ({ Component: (await import('./pages/organizer/NewShow')).NewShow }),
              },
              {
                path: '/organizer/events/:eventId/shows/:showId',
                lazy: async () => ({ Component: (await import('./pages/organizer/Show')).ManageShow }),
              },
              {
                path: '/gate',
                lazy: async () => ({ Component: (await import('./pages/Gate')).GateShows }),
              },
              {
                path: '/gate/:showId',
                lazy: async () => ({ Component: (await import('./pages/Gate')).Gate }),
              },
              {
                path: '/admin',
                lazy: async () => ({ Component: (await admin()).AdminLayout }),
                children: [
                  { index: true, element: <Navigate to="/admin/events" replace /> },
                  { path: 'events', lazy: async () => ({ Component: (await admin()).Events }) },
                  {
                    path: 'events/:eventId',
                    lazy: async () => ({ Component: (await admin()).EventReview }),
                  },
                  {
                    path: 'events/:eventId/shows/:showId',
                    lazy: async () => ({ Component: (await admin()).ShowAdmin }),
                  },
                  { path: 'orders', lazy: async () => ({ Component: (await admin()).Orders }) },
                  {
                    path: 'orders/:orderId',
                    lazy: async () => ({ Component: (await admin()).OrderAdmin }),
                  },
                  { path: 'payments', lazy: async () => ({ Component: (await admin()).Payments }) },
                  { path: 'venues', lazy: async () => ({ Component: (await admin()).Venues }) },
                  { path: 'users', lazy: async () => ({ Component: (await admin()).Users }) },
                  { path: 'outbox', lazy: async () => ({ Component: (await admin()).Outbox }) },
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
