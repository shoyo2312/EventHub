import '@fontsource/be-vietnam-pro/400.css'
import '@fontsource/be-vietnam-pro/500.css'
import '@fontsource/be-vietnam-pro/600.css'
import '@fontsource/be-vietnam-pro/700.css'
import './styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { ApiError } from './api/client'
import { Crashed, Layout, NotFound, RequireAuth } from './components/Layout'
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
      retry: (count, error) => error instanceof ApiError && error.temporary && count < 3,
      retryDelay: (count, error) =>
        error instanceof ApiError && error.retryAfter
          ? error.retryAfter * 1000
          : 1000 * 2 ** count * (0.5 + Math.random()), // spread out: everyone failed at once
    },
  },
})

const router = createBrowserRouter([
  {
    element: <Layout />,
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
        ],
      },
      { path: '*', element: <NotFound /> },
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
