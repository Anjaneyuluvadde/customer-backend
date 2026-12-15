-- Optional migration to add dedicated Flash Help tracking columns to public.bookings.
-- Run this in Supabase SQL Editor if these columns do not yet exist on public.bookings.
ALTER TABLE public.bookings
  ADD COLUMN IF NOT EXISTS flash_help_hub_id uuid REFERENCES public.flash_help_hubs(id),
  ADD COLUMN IF NOT EXISTS booking_type text;

CREATE INDEX IF NOT EXISTS idx_bookings_flash_help_hub_id
  ON public.bookings (flash_help_hub_id)
  WHERE flash_help_hub_id IS NOT NULL;
