// Native backend for protocol v2. C# 2.0; no desktop IO/network APIs.
// Native UI interception and complete object/animation presentation are separate
// capabilities: this command backend must never advertise those as implemented.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Sims3.Gameplay;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Autonomy;
using Sims3.Gameplay.CAS;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Interactions;
using Sims3.Gameplay.ActorSystems;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;
using Sims3.UI;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private static string sNativeReply;
        private static string sNativeRole = "off";
        private static string sNativeCapture;
        private static DateTime sNativeLast = DateTime.MinValue;
        private static readonly Dictionary<string, string> NativeResults = new Dictionary<string, string>();
        private static readonly Dictionary<string, string> NativeRequests = new Dictionary<string, string>();
        private static readonly Dictionary<string, GameObject> NativeObjects = new Dictionary<string, GameObject>();
        private static readonly Dictionary<GameObject, string> NativeIds = new Dictionary<GameObject, string>();
        private static readonly CommodityKind[] NativeMotives = new CommodityKind[] {
            CommodityKind.Hunger, CommodityKind.Energy, CommodityKind.Bladder,
            CommodityKind.Social, CommodityKind.Hygiene, CommodityKind.Fun };

        private static void ResetNative()
        {
            StopCatalog();
            ConfigureGate(false);
            GuestIntents.Clear(); sIntentSequence = 0; sGuestFault = null; sGuestHousehold = 0; sApplyDepth = 0;
            HudQueues.Clear(); HudCancels.Clear();
            FrozenGuests.Clear();
            sSpeedVote = -1;
            VisualTape.Clear(); ReplayDrivers.Clear(); ReplayAnimatedObjects.Clear(); sVisualSequence = sVisualApplied = 0; sVisualFault = null;
            MirrorManaged.Clear(); sMirrorBuffer = null; sMirrorEpoch = null; sMirrorRevision = 0;
            sPresentationReady = false;
            sNativeReply = sNativeCapture = null;
            sNativeRole = "off";
            NativeResults.Clear(); NativeRequests.Clear(); NativeObjects.Clear(); NativeIds.Clear();
            ObjectRows.Clear();
            sNativeLast = DateTime.MinValue;
        }

        private static void HandleNative(string[] fields)
        {
            if (fields.Length != 5 || fields[1] != sEpoch.ToString(Inv))
                throw new InvalidOperationException("Native command belongs to another world");
            string request = fields[2];
            if (request.Length == 0 || request.Length > 100) throw new InvalidOperationException("Invalid native request ID");
            string payload = Encoding.UTF8.GetString(Convert.FromBase64String(fields[4]));
            string identity = fields[3] + "|" + payload;
            sNativeLast = DateTime.UtcNow;
            // A new RPC supersedes an unfinished scan after cancellation.
            StopCatalog();
            // Read-only diagnostics can still inspect the stock queue after
            // disconnect, just like catalog_bulk. Role changes cancel the scan.
            if (fields[3] == "catalog_sliced" && (sNativeRole == "host" || sNativeRole == "off") &&
                Household.ActiveHousehold != null)
            {
                sNativeReply = null;
                sCatalogRequest = request;
                sCatalogOutput = new StringBuilder();
                if (ExportFrame != null) BeginBulk();
                sCatalogScan = ScanCatalog(sCatalogOutput);
                return;
            }
            if (NativeResults.ContainsKey(request))
            {
                if (NativeRequests[request] != identity) throw new InvalidOperationException("Native request ID reused");
                sNativeReply = NativeResults[request];
                return;
            }
            // Only non-idempotent gameplay effects need lifetime outcome retention.
            // Catalog/speed/role/heartbeat traffic must not exhaust the cache while idle.
            bool mutation = Contains(new string[] { "go_here", "interact", "cancel", "move_object", "save" }, fields[3]);
            if (mutation && NativeResults.Count >= 8192) throw new InvalidOperationException("Native outcome cache full; checkpoint and restart required");
            string result;
            try { result = request + "\tok\t" + NativeOperation(fields[3], payload.Split('\t')); }
            catch (Exception ex) { result = request + "\terror\t" + B64(ex.GetType().Name + ": " + ex.Message); }
            // A full catalog can take longer than the watchdog interval on
            // older machines. The companion was waiting for us during the RPC.
            sNativeLast = DateTime.UtcNow;
            // Cache side effects for the entire world lifetime. Read operations use unique
            // IDs but do not fill the command cache. Mutations never silently evict outcomes.
            if (mutation)
            {
                NativeRequests.Add(request, identity);
                NativeResults.Add(request, result);
            }
            sNativeReply = result;
        }

        private static void NativeWatchdog()
        {
            if ((sNativeRole == "host" || sNativeRole == "guest") && (DateTime.UtcNow - sNativeLast).TotalSeconds > 3 &&
                Sims3.Gameplay.Gameflow.CurrentGameSpeed != Sims3.SimIFace.Gameflow.GameSpeed.Pause)
            {
                sApplyDepth++;
                try { Sims3.Gameplay.Gameflow.SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed.Pause, Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates); }
                finally { sApplyDepth--; }
            }
        }

        private static string B64(string text) { return Encode64(Encoding.UTF8.GetBytes(text ?? "")); }
        private static string F(float value) { return value.ToString("R", Inv); }
        private static Vector3 NativeVector(string[] parts, int offset)
        { return new Vector3(Coordinate(parts[offset]), Coordinate(parts[offset + 1]), Coordinate(parts[offset + 2])); }

        private static Sim NativeActor(string id, string household)
        {
            SimDescription desc = SimDescription.Find(ulong.Parse(id, Inv));
            if (desc == null || desc.Household == null || desc.Household.HouseholdId.ToString(Inv) != household || desc.CreatedSim == null)
                throw new InvalidOperationException("Native actor absent or household membership changed");
            return desc.CreatedSim;
        }

        private static GameObject NativeTarget(string id)
        {
            if (id.StartsWith("o:"))
            {
                GameObject obj;
                if (!NativeObjects.TryGetValue(id, out obj) || obj == null || obj.HasBeenDestroyed)
                    throw new InvalidOperationException("Native object no longer exists");
                return obj;
            }
            SimDescription desc = SimDescription.Find(ulong.Parse(id, Inv));
            if (desc == null || desc.CreatedSim == null) throw new InvalidOperationException("Target sim is absent");
            return desc.CreatedSim;
        }

        private static string NativeObjectId(GameObject obj)
        {
            Sim sim = obj as Sim;
            if (sim != null && sim.SimDescription != null) return sim.SimDescription.SimDescriptionId.ToString(Inv);
            string id;
            if (NativeIds.TryGetValue(obj, out id)) return id;
            // Host assigns IDs. Guest binding must use baseline resource/lot/position,
            // not assume this runtime ObjectGuid equals the guest's ObjectGuid.
            id = "o:" + obj.ObjectId.Value.ToString(Inv);
            NativeIds.Add(obj, id); NativeObjects.Add(id, obj);
            return id;
        }

        private static string NativeOperation(string op, string[] p)
        {
            if (op == "info")
            {
                if (Household.ActiveHousehold != null && p.Length == 1 && p[0] == "frames")
                    PrepareBulk();
                if (Household.ActiveHousehold != null && p.Length == 1 && p[0] == "blocks")
                    PrepareBlocks();
                return "backend-v5\tgo_here,interact,cancel,menu,move_object,save\tcatalog=sliced-v1\tinput_gate=" + (GateAvailable() ? "installed" : "missing") +
                    (ExportFrame != null ? "\tframes=ready\tbinding=bulk-v1\tobject_delta=v1" : "\tframes=paged\tbinding=pages-v1\tobject_delta=pages-v1") +
                    "\tobject_mirror=transforms-scalars-lifecycle\tcontainers=inventory-slot\tanimation_mirror=" +
                    (Household.ActiveHousehold == null ? "deferred" : InstallBoundaries() ? "boundary-stream" : "missing") +
                    "\tcontrols=combined-v1\thud_queue=display-cancel\tmenus=variants-picker-objects\tworld_gate=alarm-dispatch-execution-motive-partial\tnative_role=" + sNativeRole +
                    "\tphase=" + (Household.ActiveHousehold == null ? "select-household" : "household") + "\tpresentation_fault=" + B64(sVisualFault ?? "");
            }
            if (op == "role")
            {
                if (p.Length != 1 || (p[0] != "host" && p[0] != "off" && p[0] != "guest")) throw new InvalidOperationException("Unsupported native role");
                if (sNativeRole == "guest" && p[0] != "guest") throw new InvalidOperationException("Reload a checkpoint before leaving the guest simulation role");
                if (p[0] != "off" && Household.ActiveHousehold == null) throw new InvalidOperationException("Select an active household first");
                ConfigureGate(p[0] == "guest");
                sGuestHousehold = p[0] == "guest" ? Household.ActiveHousehold.HouseholdId : 0;
                sNativeRole = p[0]; if (sNativeRole != "off") ConfigureSpeedCapture(); Release(); return sNativeRole;
            }
            if (Household.ActiveHousehold == null) throw new InvalidOperationException("Select an active household first");
            if (op == "describe_object")
            {
                if (p.Length != 1) throw new InvalidOperationException("One object identity required");
                GameObject obj = NativeTarget(p[0]);
                ObjectGuid parent = Slots.GetParentId(obj.ObjectId);
                GameObject owner = parent.IsValid ? parent.ObjectFromId<GameObject>() : null;
                bool bone = false;
                Slot slot = parent.IsValid ? Slots.GetParentSlot(obj.ObjectId, ref bone) : (Slot)0;
                return "type=" + obj.GetType().FullName + "\tnative_id=" + obj.ObjectId.Value.ToString(Inv) +
                    "\tparent_type=" + (owner == null ? "" : owner.GetType().FullName) + "\tslot=" + slot.ToString() +
                    "\toccupant=" + (parent.IsValid && !bone ? Slots.GetContainedObject(parent, (uint)slot).Value.ToString(Inv) : "0");
            }
            if (op == "poll_speed") return sSpeedVote.ToString(Inv);
            if (op == "ack_speed") { if (sSpeedVote == int.Parse(p[0], Inv)) sSpeedVote = -1; return "acked"; }
            if (op == "poll_controls")
            {
                if (sNativeRole != "guest") throw new InvalidOperationException("Guest role required");
                return sSpeedVote.ToString(Inv) + "\t" + PollGuestInput();
            }
            if (op == "poll_input") { if (sNativeRole != "guest") throw new InvalidOperationException("Guest role required"); return PollGuestInput(); }
            if (op == "ack_input") { AckGuestInput(long.Parse(p[0], Inv)); return "acked"; }
            if (op == "guest_pause") { PauseLocalClock(); return "paused"; }
            if (op == "catalog") { sNativeCapture = NativeCapture(); return sNativeCapture.Length.ToString(Inv); }
            if (op == "catalog_bulk") return PublishBulk(NativeCapture());
            if (op == "page")
            {
                int start = int.Parse(p[0], Inv);
                if (sNativeCapture == null || start < 0 || start > sNativeCapture.Length) throw new InvalidOperationException("Invalid snapshot page");
                return B64(sNativeCapture.Substring(start, Math.Min(4000, sNativeCapture.Length - start)));
            }
            if (op == "bind" || op.StartsWith("mirror_")) return MirrorOperation(op, p);
            if (sNativeRole != "host") throw new InvalidOperationException("Host role required for native backend");
            if (op == "capture") { sNativeCapture = NativeCapture(); return sNativeCapture.Length.ToString(Inv); }
            if (op == "page")
            {
                int start = int.Parse(p[0], Inv);
                if (sNativeCapture == null || start < 0 || start > sNativeCapture.Length) throw new InvalidOperationException("Invalid snapshot page");
                return B64(sNativeCapture.Substring(start, Math.Min(4000, sNativeCapture.Length - start)));
            }
            if (op == "speed")
            {
                int speed = int.Parse(p[0], Inv);
                if (speed < 0 || speed > 3) throw new InvalidOperationException("Invalid speed");
                Sims3.SimIFace.Gameflow.GameSpeed value = speed == 0 ? Sims3.SimIFace.Gameflow.GameSpeed.Pause :
                    speed == 1 ? Sims3.SimIFace.Gameflow.GameSpeed.Normal : speed == 2 ? Sims3.SimIFace.Gameflow.GameSpeed.Double : Sims3.SimIFace.Gameflow.GameSpeed.Triple;
                sApplyDepth++;
                try { Sims3.Gameplay.Gameflow.SetGameSpeed(value, Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates); }
                finally { sApplyDepth--; }
                return speed.ToString(Inv);
            }
            if (op == "save") return NativeSave(p[0]);
            if (op == "move_object")
            {
                GameObject target = NativeTarget(p[1]);
                Household home = null;
                foreach (Household h in Household.sHouseholdList) if (h.HouseholdId.ToString(Inv) == p[0]) { home = h; break; }
                if (target is Sim || home == null || home.LotHome == null || target.LotCurrent != home.LotHome)
                    throw new InvalidOperationException("Cannot move an object outside owned home lot");
                target.SetPosition(NativeVector(p, 2));
                return "moved";
            }
            Sim actor = NativeActor(p[1], p[0]);
            if (actor.InteractionQueue == null) throw new InvalidOperationException("Actor has no native queue");
            if (op == "describe_queue")
            {
                StringBuilder rows = new StringBuilder();
                foreach (InteractionInstance item in actor.InteractionQueue.InteractionList)
                {
                    rows.Append(item.Id.ToString(Inv)).Append(' ').Append(item.GetType().Name);
                    Terrain.GoHere route = item as Terrain.GoHere;
                    if (route != null) rows.Append(' ').Append(route.GetPriority().Level).Append(' ').Append(F(route.GetPriority().Value)).Append(" flags=").Append(RouteFlags(route).ToString("X", Inv));
                    rows.Append('\n');
                }
                return rows.ToString();
            }
            if (op == "cancel")
            {
                ulong iid = ulong.Parse(p[2], Inv);
                foreach (InteractionInstance interaction in new List<InteractionInstance>(actor.InteractionQueue.InteractionList))
                    if (interaction.Id == iid) { actor.InteractionQueue.CancelInteraction(interaction, false); return "cancelled"; }
                return "already-absent";
            }
            if (op == "go_here")
            {
                Vector3 position = NativeVector(p, 2);
                InteractionDefinition definition = Terrain.GoHere.GetSingleton(actor, position);
                Terrain.GoHere instance = definition.CreateInstance(Terrain.Singleton, actor,
                    new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true) as Terrain.GoHere;
                if (instance == null) throw new InvalidOperationException("Native GoHere unavailable");
                instance.SetDestination(position, false);
                MarkPlayerRoute(instance);
                if (!actor.InteractionQueue.Add(instance)) throw new InvalidOperationException("Native route rejected by queue");
                return instance.Id.ToString(Inv);
            }
            if (op == "menu" || op == "interact")
            {
                GameObject target = NativeTarget(p[2]);
                List<InteractionObjectPair> pairs = target.Charred ? target.GetCharredInteractions(actor) : target.InInventory ? target.GetAllInventoryInteractionsForActor(actor) : target.GetAllInteractionsForActor(actor);
                StringBuilder choices = new StringBuilder();
                InteractionDefinition selected = null;
                int count = 0;
                foreach (InteractionObjectPair pair in pairs)
                {
                    string name = pair.InteractionDefinition.GetType().FullName;
                    choices.Append(B64(name)).Append('\n');
                    if (op == "interact" && name == p[3] && (p.Length == 4 || Choice(pair.InteractionDefinition, actor, target, pair) == p[4] + "\t" + p[5] + "\t" + p[6])) { selected = pair.InteractionDefinition; count++; }
                }
                if (op == "menu") return B64(choices.ToString());
                // Ambiguous menus/pickers are refused; do not guess a variant or run a
                // client-provided type with Activator/Invoke.
                if (count != 1) throw new InvalidOperationException("Native interaction definition absent or ambiguous");
                InteractionInstance instance = selected.CreateInstance(target, actor,
                    new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true);
                if (instance != null && p.Length == 8) instance.SelectedObjects = ResolveSelected(p[7]);
                if (instance == null || !actor.InteractionQueue.Add(instance)) throw new InvalidOperationException("Native interaction queue rejected action");
                return instance.Id.ToString(Inv);
            }
            throw new InvalidOperationException("Unsupported native operation");
        }

        // Reuse formatting for stationary objects. Sample all fields every
        // capture, including mutable properties emitted separately as P rows.
        private sealed class ObjectRow
        {
            public string Alias, Identity, Wire;
            public ResourceKey Resource;
            public ulong Lot;
            public Vector3 Position, Forward;
            public bool Charred, Inventory;
        }
        private static readonly Dictionary<GameObject, ObjectRow> ObjectRows = new Dictionary<GameObject, ObjectRow>();
        private static bool EqualPose(Vector3 a, Vector3 b) { return a.x == b.x && a.y == b.y && a.z == b.z; }
        private static string CaptureObjectRow(GameObject obj)
        {
            ResourceKey key = obj.GetResourceKey();
            Vector3 pos = obj.Position, forward = obj.ForwardVector;
            string alias = NativeObjectId(obj), token = ObjectIdentity(obj);
            Lot lot = obj.LotCurrent;
            ulong lotId = lot == null ? 0UL : lot.LotId;
            bool charred = obj.Charred, inventory = obj.InInventory;
            ObjectRow row;
            if (ObjectRows.TryGetValue(obj, out row) && row.Alias == alias && row.Identity == token &&
                row.Lot == lotId && row.Charred == charred && row.Inventory == inventory &&
                EqualPose(row.Position, pos) && EqualPose(row.Forward, forward) &&
                row.Resource.InstanceId == key.InstanceId && row.Resource.TypeId == key.TypeId &&
                row.Resource.GroupId == key.GroupId) return row.Wire;
            if (row == null) { row = new ObjectRow(); ObjectRows.Add(obj, row); }
            row.Wire = new StringBuilder(300).Append("O\t").Append(alias).Append('\t').Append(B64(key.InstanceId.ToString(Inv) + "," + key.TypeId.ToString(Inv) + "," + key.GroupId.ToString(Inv))).Append('\t').Append(lotId.ToString(Inv)).Append('\t')
                .Append(F(pos.x)).Append('\t').Append(F(pos.y)).Append('\t').Append(F(pos.z)).Append('\t').Append(charred ? "1" : "0").Append('\t').Append(inventory ? "1" : "0")
                .Append('\t').Append(F(forward.x)).Append('\t').Append(F(forward.y)).Append('\t').Append(F(forward.z))
                .Append('\t').Append(token).Append('\t').Append(B64(obj.GetType().FullName)).Append('\n').ToString();
            row.Position = pos; row.Forward = forward; row.Alias = alias; row.Identity = token;
            row.Lot = lotId; row.Resource = key; row.Charred = charred; row.Inventory = inventory;
            return row.Wire;
        }

        private static string NativeCapture()
        {
            StringBuilder output = new StringBuilder();
            using (IEnumerator<int> scan = ScanCatalog(output)) while (scan.MoveNext()) { }
            return output.ToString();
        }

        private static IEnumerator<int> ScanCatalog(StringBuilder output)
        {
            if (sVisualFault != null) throw new InvalidOperationException(sVisualFault);
            List<GameObject> destroyed = new List<GameObject>();
            foreach (GameObject obj in NativeIds.Keys) if (obj.HasBeenDestroyed) destroyed.Add(obj);
            foreach (GameObject obj in destroyed) { NativeObjects.Remove(NativeIds[obj]); NativeIds.Remove(obj); ObjectRows.Remove(obj); }
            ContainmentCapture containment = new ContainmentCapture();
            using (IEnumerator<int> scan = ScanContainment(containment))
                while (scan.MoveNext()) yield return 0;
            int work = 0;
            foreach (GameObject obj in containment.Entities)
            {
                if (++work % 32 == 0) yield return 0;
                if (obj == null || obj is Sim || obj is Terrain || obj is Lot) continue;
                if (obj.HasBeenDestroyed || obj.InInventory != containment.Owners.ContainsKey(NativeObjectId(obj)))
                    throw new InvalidOperationException("Object changed during capture");
                output.Append(CaptureObjectRow(obj));
                CaptureObjectScalars(output, obj);
                if (output.Length > 8 * 1024 * 1024) throw new InvalidOperationException("Native world snapshot too large");
            }
            foreach (string line in containment.Rows)
            {
                output.Append(line).Append('\n');
                if (++work % 64 == 0) yield return 0;
            }
            // Sample actors, queues, clock and presentation together at publication.
            CaptureActors(output);
            CapturePresentation(output);
        }

        private static void CaptureActors(StringBuilder output)
        {
            int speed = (int)Sims3.Gameplay.Gameflow.CurrentGameSpeed;
            if (Sims3.Gameplay.Gameflow.CurrentGameSpeed == Sims3.SimIFace.Gameflow.GameSpeed.Pause) speed = 0;
            else if (Sims3.Gameplay.Gameflow.CurrentGameSpeed == Sims3.SimIFace.Gameflow.GameSpeed.Normal) speed = 1;
            else if (Sims3.Gameplay.Gameflow.CurrentGameSpeed == Sims3.SimIFace.Gameflow.GameSpeed.Double) speed = 2;
            else speed = 3;
            output.Append("T\t").Append(sEpoch.ToString(Inv)).Append('\t').Append(sTick.ToString(Inv)).Append('\t').Append(SimClock.CurrentTicks.ToString(Inv)).Append('\t').Append(speed.ToString(Inv)).Append('\n');
            foreach (Household house in Household.sHouseholdList)
            {
                if (house == null) continue;
                output.Append("H\t").Append(house.HouseholdId.ToString(Inv)).Append('\t').Append(house.FamilyFunds.ToString(Inv)).Append('\t')
                    .Append(house.LotHome == null ? "0" : house.LotHome.LotId.ToString(Inv)).Append('\n');
            }
            foreach (Sim sim in LotManager.Actors)
            {
                if (sim == null || sim.SimDescription == null || sim.Household == null) continue;
                Vector3 pos = sim.Position;
                output.Append("S\t").Append(sim.SimDescription.SimDescriptionId.ToString(Inv)).Append('\t').Append(sim.Household.HouseholdId.ToString(Inv)).Append('\t')
                    .Append(sim.LotCurrent == null ? "0" : sim.LotCurrent.LotId.ToString(Inv)).Append('\t').Append(F(pos.x)).Append('\t').Append(F(pos.y)).Append('\t').Append(F(pos.z));
                foreach (CommodityKind motive in NativeMotives) output.Append('\t').Append(sim.Motives == null ? "0" : F(sim.Motives.GetValue(motive)));
                output.Append('\t').Append(F(sim.ForwardVector.x)).Append('\t').Append(F(sim.ForwardVector.y)).Append('\t').Append(F(sim.ForwardVector.z));
                output.Append('\n');
                if (sim.InteractionQueue != null)
                    foreach (InteractionInstance interaction in sim.InteractionQueue.InteractionList)
                        CaptureQueue(output, sim, interaction);
            }
        }

        private static string NativeSave(string id)
        {
            if (id.Length == 0 || id.Length > 80) throw new InvalidOperationException("Invalid save ID");
            foreach (char ch in id) if (!(char.IsLetterOrDigit(ch) || ch == '_' || ch == '-')) throw new InvalidOperationException("Invalid save ID character");
            if (Sims3.Gameplay.Gameflow.CurrentGameSpeed != Sims3.SimIFace.Gameflow.GameSpeed.Pause)
                throw new InvalidOperationException("Pause the host before saving");
            if (GameStates.HasTravelData || GameStates.MovingWorldName != null) throw new InvalidOperationException("Travel/moving saves not supported");
            if (Responder.Instance == null || Responder.Instance.OptionsModel == null || !Responder.Instance.OptionsModel.CanSaveGame())
                throw new InvalidOperationException("Native game cannot save in its current state");
            string name = "Coop_" + id + ".sims3";
            PrimeObjectIdentities();
            IOptionsModel model = Responder.Instance.OptionsModel;
            if (model.SaveGameInProgress) throw new InvalidOperationException("Another game save is in progress");
            string previousName = model.SaveName;
            bool saved = false;
            model.SaveName = name;
            try
            {
                // synchronous, new save file, no Save As name dialog. Unlike
                // LoadSaveManager.SaveGame alone this also writes Meta.data and
                // the thumbnails required for the game's load menu.
                saved = model.SaveGame(true, true, false);
                if (!saved) throw new InvalidOperationException("Native game save failed");
            }
            finally { if (!saved) model.SaveName = previousName; }
            return name;
        }
    }
}
