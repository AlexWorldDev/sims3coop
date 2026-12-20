using System;
using System.Collections.Generic;
using System.Text;
using Sims3.Gameplay.CAS;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private static IEnumerator<int> sCatalogScan;
        private static StringBuilder sCatalogOutput;
        private static string sCatalogRequest;

        private static void StopCatalog()
        {
            if (sCatalogScan != null) sCatalogScan.Dispose();
            sCatalogScan = null;
            sCatalogRequest = null;
            sCatalogOutput = null;
        }

        private static void AdvanceCatalog()
        {
            // Never run TS3 APIs on a background thread. Yield to the game's
            // scheduler between batches, even when the wall clock changes.
            long start = DateTime.UtcNow.Ticks;
            sNativeLast = DateTime.UtcNow;
            try
            {
                if (Household.ActiveHousehold == null || (sNativeRole != "host" && sNativeRole != "off"))
                    throw new InvalidOperationException("Household no longer available for catalog capture");
                int batches = 0;
                bool done = false;
                try
                {
                    while (sCatalogScan.MoveNext())
                    {
                        // Flush complete rows without building a multi-megabyte
                        // contiguous string. Readers reject the odd sequence
                        // until the final actor/clock snapshot is committed.
                        if (ExportFrame != null && sCatalogOutput.Length >= 16384)
                        {
                            AppendBulk(sCatalogOutput.ToString());
                            sCatalogOutput.Length = 0;
                        }
                        // Keep the 12 ms frame budget. Only the safety cap for
                        // coarse timers should limit cheap, cached batches.
                        if (++batches >= 256 || DateTime.UtcNow.Ticks - start >= 120000) return;
                    }
                    done = true;
                }
                catch (InvalidOperationException)
                {
                    // Ownership may change between ticks. Discard partial data
                    // and take one coherent sample before reporting a failure.
                    if (Sims3.Gameplay.Gameflow.CurrentGameSpeed == Sims3.SimIFace.Gameflow.GameSpeed.Pause) throw;
                }
                string sequence;
                if (ExportFrame == null)
                {
                    sNativeCapture = done ? sCatalogOutput.ToString() : NativeCapture();
                    sequence = sNativeCapture.Length.ToString(Inv);
                }
                else if (done)
                {
                    AppendBulk(sCatalogOutput.ToString());
                    sequence = EndBulk();
                }
                else sequence = PublishBulk(NativeCapture());
                sNativeReply = sCatalogRequest + "\tok\t" + sequence;
            }
            catch (Exception ex)
            {
                sNativeReply = sCatalogRequest + "\terror\t" + B64(ex.GetType().Name + ": " + ex.Message);
            }
            StopCatalog();
            sNativeLast = DateTime.UtcNow;
        }
    }
}
