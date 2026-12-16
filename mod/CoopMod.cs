// C# 2.0. Compile with /nostdlib against the installed game's own runtime.
// Transport stays outside TS3: its embedded Mono does not provide desktop IO/network APIs.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Sims3.Gameplay;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.CAS;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;

[assembly: Tunable]

namespace Sims3Coop
{
    public class Bootstrap
    {
        [Tunable] protected static bool kInstantiator = false;
        static Bootstrap()
        {
            // Native animation interfaces are still being initialized here.
            // Attach presentation adapters only when the companion explicitly
            // inspects/starts a session after a live household is available.
            World.OnWorldQuitEventHandler += new EventHandler(Coop.OnWorldQuit);
            World.OnWorldLoadFinishedEventHandler += new EventHandler(Coop.OnWorldLoaded);
        }
    }

    public static partial class Coop
    {
        private const int Slot = 16384;
        private const int Outbound = 64;
        private const int Inbound = 64 + Slot;
        // A public managed array is the sole bridge. Companion scans for this marker + live heartbeat.
        public static readonly byte[] Mailbox = new byte[64 + 2 * Slot];
        private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
        private static readonly Dictionary<ulong, Sim> Gated = new Dictionary<ulong, Sim>();
        private static long sEpoch;
        private static int sTick, sOutSeq, sInSeq, sGeneration, sMissing;
        private static DateTime sLastCommand = DateTime.MinValue;
        private static bool sWorldLoaded;

        public static void OnWorldLoaded(object sender, EventArgs e)
        {
            sWorldLoaded = true;
            ForgetPresentation(sender, e);
            Release();
            Array.Clear(Mailbox, 0, Mailbox.Length);
            byte[] magic = Encoding.UTF8.GetBytes("S3COOP_V1_4097AEE14B9C4B2691F0AB");
            Buffer.BlockCopy(magic, 0, Mailbox, 0, magic.Length);
            PutInt(32, 1);
            PutInt(36, Mailbox.Length);
            sEpoch = DateTime.UtcNow.Ticks;
            ResetNative();
            LoadObjectIdentities();
            ReleaseBulk();
            Buffer.BlockCopy(BitConverter.GetBytes(sEpoch), 0, Mailbox, 48, 8);
            sTick = sOutSeq = sInSeq = sMissing = 0;
            sLastCommand = DateTime.MinValue;
            sGeneration++;
            PrepareJoinPause();
            Schedule(sGeneration);
        }

        public static void OnWorldQuit(object sender, EventArgs e)
        {
            sWorldLoaded = false;
            sGeneration++;
            try { Release(); ResetNative(); ForgetPresentation(sender, e); }
            finally
            {
                ForgetObjectIdentities();
                // Invalidate all IPC headers, including an already attached companion.
                Array.Clear(Mailbox, 0, Mailbox.Length);
                ReleaseBulk();
            }
        }

        private static void Schedule(int generation)
        {
            // Gameplay.OneShotFunctionTask increments UIManager.TaskCount. A
            // recurring chain keeps that count above zero and prevents PlayFlow
            // from activating a newly selected household. The timed UI task is
            // non-blocking and must keep pumping while the simulation is paused.
            Simulator.AddObject(new Sims3.UI.OneShotFunctionTask(new Sims3.UI.Function(new Pump(generation).Run),
                StopWatch.TickStyles.Seconds, sCatalogScan == null ? 0.05f : 0.001f, false, false));
        }

        private sealed class Pump
        {
            private readonly int mGeneration;
            public Pump(int generation) { mGeneration = generation; }
            public void Run()
            {
                if (!sWorldLoaded || mGeneration != sGeneration) return;
                try
                {
                    sTick++;
                    PutInt(40, sTick);
                    if (ExportFrame != null)
                    {
                        BulkInt(ExportFrame, 56, sTick);
                        BulkInt(ImportFrame, 56, sTick);
                    }
                    Household own = Household.ActiveHousehold;
                    PauseOnActivation(own);
                    ApplyIncoming(own);
                    if (sCatalogScan != null) AdvanceCatalog();
                    if (own == null) { Release(); Publish(Capture(null)); return; }
                    NativeWatchdog();
                    SuppressGuestMotives();
                    if ((DateTime.UtcNow - sLastCommand).TotalSeconds > 3) Release();
                    Publish(Capture(own));
                }
                catch (Exception ex)
                {
                    Release();
                    Publish("ERROR|" + ex.GetType().Name + ": " + Clean(ex.Message));
                }
                finally { if (sWorldLoaded && mGeneration == sGeneration) Schedule(mGeneration); }
            }
        }

        private static string Clean(string text)
        {
            return (text ?? "").Replace('|', ' ').Replace('\n', ' ').Replace('\r', ' ');
        }

        private static void PutInt(int offset, int value)
        {
            Buffer.BlockCopy(BitConverter.GetBytes(value), 0, Mailbox, offset, 4);
        }

        private static void Publish(string text)
        {
            byte[] data = Encoding.UTF8.GetBytes(text);
            if (data.Length > Slot - 8) data = Encoding.UTF8.GetBytes("ERROR|Mailbox snapshot too large");
            sOutSeq += 2;
            PutInt(Outbound, sOutSeq - 1);
            PutInt(Outbound + 4, data.Length);
            Buffer.BlockCopy(data, 0, Mailbox, Outbound + 8, data.Length);
            PutInt(Outbound, sOutSeq);
        }

        private static string Capture(Household own)
        {
            if (own == null) return "STATE|" + sEpoch.ToString(Inv) + "|" + sTick.ToString(Inv) + "|0|0|Select a household||0" +
                (sNativeReply == null ? "" : "|" + Encode64(Encoding.UTF8.GetBytes(sNativeReply)));
            StringBuilder sims = new StringBuilder();
            int count = 0;
            // Stable SimDescriptionId, not runtime ObjectGuid, crosses the network.
            foreach (Sim sim in LotManager.Actors)
            {
                if (sim == null || sim.Household != own || sim.SimDescription == null) continue;
                if (++count > 24) throw new InvalidOperationException("Maximum 24 instantiated household sims");
                if (sims.Length != 0) sims.Append(';');
                Vector3 p = sim.Position;
                sims.Append(sim.SimDescription.SimDescriptionId.ToString(Inv)).Append(',');
                sims.Append(sim.LotCurrent == null ? "0" : sim.LotCurrent.LotId.ToString(Inv)).Append(',');
                sims.Append(p.x.ToString("R", Inv)).Append(',').Append(p.y.ToString("R", Inv)).Append(',').Append(p.z.ToString("R", Inv));
            }
            return "STATE|" + sEpoch.ToString(Inv) + "|" + sTick.ToString(Inv) + "|" +
                own.HouseholdId.ToString(Inv) + "|" + own.FamilyFunds.ToString(Inv) + "|" +
                Clean(own.Name) + "|" + sims.ToString() + "|" + sMissing.ToString(Inv) +
                (sNativeReply == null ? "" : "|" + Encode64(Encoding.UTF8.GetBytes(sNativeReply)));
        }

        private sealed class Target
        {
            public ulong Id;
            public Vector3 Position;
        }

        private static float Coordinate(string text)
        {
            float value = float.Parse(text, Inv);
            if (float.IsNaN(value) || float.IsInfinity(value) || Math.Abs(value) > 1000000f)
                throw new InvalidOperationException("Invalid remote coordinate");
            return value;
        }

        private static void ApplyIncoming(Household own)
        {
            int seq = BitConverter.ToInt32(Mailbox, Inbound);
            if (seq == 0 || seq == sInSeq || (seq & 1) != 0) return;
            int length = BitConverter.ToInt32(Mailbox, Inbound + 4);
            if (length < 0 || length > Slot - 8) return;
            byte[] copy = new byte[length];
            Buffer.BlockCopy(Mailbox, Inbound + 8, copy, 0, length);
            if (seq != BitConverter.ToInt32(Mailbox, Inbound) || length != BitConverter.ToInt32(Mailbox, Inbound + 4)) return;
            string[] fields = Encoding.UTF8.GetString(copy).Split('|');
            if (fields.Length > 0 && fields[0] == "NATIVE")
            {
                sInSeq = seq;
                PutInt(44, seq);
                HandleNative(fields);
                return;
            }
            if (fields.Length != 6 || fields[0] != "APPLY") throw new InvalidOperationException("Invalid bridge command");
            if (own == null) throw new InvalidOperationException("Select an active household before applying gameplay state");
            if (fields[1] != sEpoch.ToString(Inv) || fields[2] != own.HouseholdId.ToString(Inv))
            { Release(); return; }
            ulong remoteId = ulong.Parse(fields[3], Inv);
            if (remoteId == own.HouseholdId) throw new InvalidOperationException("Local household overwrite blocked");
            sInSeq = seq;
            if (remoteId == 0) { Release(); sLastCommand = DateTime.UtcNow; return; }
            Household remote = null;
            foreach (Household household in Household.sHouseholdList)
                if (household != null && household.HouseholdId == remoteId) { remote = household; break; }
            if (remote == null) throw new InvalidOperationException("Remote household not found in this save");
            int funds = int.Parse(fields[4], Inv);
            if (funds < -100000000 || funds > 100000000) throw new InvalidOperationException("Invalid funds");
            List<Target> targets = new List<Target>();
            Dictionary<ulong, bool> ids = new Dictionary<ulong, bool>();
            if (fields[5].Length > 0)
            {
                string[] entries = fields[5].Split(';');
                if (entries.Length > 24) throw new InvalidOperationException("Too many remote sims");
                foreach (string entry in entries)
                {
                    string[] parts = entry.Split(',');
                    if (parts.Length != 4) throw new InvalidOperationException("Invalid sim entry");
                    Target target = new Target();
                    target.Id = ulong.Parse(parts[0], Inv);
                    if (target.Id == 0 || ids.ContainsKey(target.Id)) throw new InvalidOperationException("Invalid sim identity");
                    ids.Add(target.Id, true);
                    SimDescription desc = SimDescription.Find(target.Id);
                    if (desc == null || desc.Household != remote) throw new InvalidOperationException("Remote sim membership mismatch");
                    target.Position = new Vector3(Coordinate(parts[1]), Coordinate(parts[2]), Coordinate(parts[3]));
                    targets.Add(target);
                }
            }
            // Parse and validate the whole frame before changing game state.
            ReleaseExcept(ids);
            sMissing = 0;
            foreach (Target target in targets)
            {
                Sim sim = SimDescription.Find(target.Id).CreatedSim;
                if (sim == null) { sMissing++; continue; }
                if (!Gated.ContainsKey(target.Id) && sim.Autonomy != null)
                {
                    sim.Autonomy.IncrementAutonomyDisabled();
                    Gated.Add(target.Id, sim);
                    if (sim.InteractionQueue != null) sim.InteractionQueue.CancelAllInteractions();
                }
                sim.SetPosition(target.Position);
            }
            remote.ModifyFamilyFunds(funds - remote.FamilyFunds);
            sLastCommand = DateTime.UtcNow;
        }

        private static void ReleaseExcept(Dictionary<ulong, bool> retained)
        {
            List<ulong> remove = new List<ulong>();
            foreach (KeyValuePair<ulong, Sim> item in Gated)
            {
                if (retained.ContainsKey(item.Key)) continue;
                try { if (item.Value.Autonomy != null) item.Value.Autonomy.DecrementAutonomyDisabled(); }
                catch (Exception) { /* World disposal may already have destroyed this actor. */ }
                remove.Add(item.Key);
            }
            foreach (ulong id in remove) Gated.Remove(id);
        }

        private static void Release()
        {
            ReleaseExcept(new Dictionary<ulong, bool>());
            sMissing = 0;
        }
    }
}
