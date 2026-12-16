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
                        if (++batches >= 48 || DateTime.UtcNow.Ticks - start >= 120000) return;
                    }
                    done = true;
                }
                catch (InvalidOperationException)
                {
                    // Ownership may change between ticks. Discard partial data
                    // and take one coherent sample before reporting a failure.
                    if (Sims3.Gameplay.Gameflow.CurrentGameSpeed == Sims3.SimIFace.Gameflow.GameSpeed.Pause) throw;
                }
                string text = done ? sCatalogOutput.ToString() : NativeCapture();
                string sequence;
                if (ExportFrame == null)
                {
                    sNativeCapture = text;
                    sequence = text.Length.ToString(Inv);
                }
                else sequence = PublishBulk(text);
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
