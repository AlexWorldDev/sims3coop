// TEST DOUBLE ONLY. These signatures let the real mod source run in a synthetic
// process. Passing this fixture is NOT evidence that the game API is compatible.
using System;
using System.Collections.Generic;
using System.Threading;

namespace Sims3.SimIFace
{
    [AttributeUsage(AttributeTargets.All)] public sealed class TunableAttribute : Attribute { }
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float a, float b, float c) { x = a; y = b; z = c; }
    }
    public static class World { public static event EventHandler OnWorldLoadFinishedEventHandler; }
    public static class StopWatch { public enum TickStyles { Seconds } }
    public static class Simulator
    {
        public static Queue<Sims3.Gameplay.Utilities.OneShotFunctionTask> Tasks = new Queue<Sims3.Gameplay.Utilities.OneShotFunctionTask>();
        public static void AddObject(object task) { Tasks.Enqueue((Sims3.Gameplay.Utilities.OneShotFunctionTask)task); }
    }
}
namespace Sims3.Gameplay.Utilities
{
    public delegate void Function();
    public class OneShotFunctionTask
    {
        public Function Action;
        public OneShotFunctionTask(Function action, Sims3.SimIFace.StopWatch.TickStyles style, float delay) { Action = action; }
    }
}
namespace Sims3.Gameplay.CAS
{
    public class SimDescription
    {
        public static Dictionary<ulong, SimDescription> All = new Dictionary<ulong, SimDescription>();
        public ulong SimDescriptionId;
        public Sims3.Gameplay.Core.Household Household;
        public Sims3.Gameplay.Actors.Sim CreatedSim;
        public static SimDescription Find(ulong id) { return All.ContainsKey(id) ? All[id] : null; }
    }
}
namespace Sims3.Gameplay.Core
{
    public class Household
    {
        public static Household ActiveHousehold;
        public static List<Household> sHouseholdList = new List<Household>();
        public ulong HouseholdId;
        public int FamilyFunds;
        public string Name;
        public void ModifyFamilyFunds(int delta) { FamilyFunds += delta; }
    }
    public class Lot { public ulong LotId; }
    public static class LotManager { public static List<Sims3.Gameplay.Actors.Sim> Actors = new List<Sims3.Gameplay.Actors.Sim>(); }
}
namespace Sims3.Gameplay.Actors
{
    public class AutonomyDouble
    {
        public int Disabled;
        public void IncrementAutonomyDisabled() { Disabled++; }
        public void DecrementAutonomyDisabled() { Disabled--; }
    }
    public class QueueDouble { public void CancelAllInteractions() { } }
    public class Sim
    {
        public Sims3.Gameplay.CAS.SimDescription SimDescription;
        public Sims3.Gameplay.Core.Household Household;
        public Sims3.Gameplay.Core.Lot LotCurrent;
        public Sims3.SimIFace.Vector3 Position;
        public AutonomyDouble Autonomy = new AutonomyDouble();
        public QueueDouble InteractionQueue = new QueueDouble();
        public void SetPosition(Sims3.SimIFace.Vector3 position) { Position = position; }
    }
}

internal static class SyntheticGame
{
    private static void Main(string[] args)
    {
        bool second = args.Length > 0 && args[0] == "two";
        var own = new Sims3.Gameplay.Core.Household { HouseholdId = second ? 202UL : 101UL, FamilyFunds = second ? 17000 : 16000, Name = "FixtureOwn" };
        var remote = new Sims3.Gameplay.Core.Household { HouseholdId = second ? 101UL : 202UL, FamilyFunds = second ? 16000 : 17000, Name = "FixtureRemote" };
        Sims3.Gameplay.Core.Household.ActiveHousehold = own;
        Sims3.Gameplay.Core.Household.sHouseholdList.Add(own);
        Sims3.Gameplay.Core.Household.sHouseholdList.Add(remote);
        var one = MakeSim(second ? 2001UL : 1001UL, own, second ? 999UL : 11UL);
        var two = MakeSim(second ? 1001UL : 2001UL, remote, second ? 11UL : 999UL);
        if (second) one.SetPosition(new Sims3.SimIFace.Vector3(2500, 0, 500));
        Sims3Coop.Coop.OnWorldLoaded(null, EventArgs.Empty);
        for (int tick = 0; tick < 240; tick++)
        {
            Thread.Sleep(250);
            if (Sims3.SimIFace.Simulator.Tasks.Count > 0) Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
            Console.WriteLine("REPORT|" + two.Position.x.ToString(System.Globalization.CultureInfo.InvariantCulture) + "|" +
                remote.FamilyFunds + "|" + two.Autonomy.Disabled);
        }
        GC.KeepAlive(one);
    }

    private static Sims3.Gameplay.Actors.Sim MakeSim(ulong id, Sims3.Gameplay.Core.Household household, ulong lot)
    {
        var desc = new Sims3.Gameplay.CAS.SimDescription { SimDescriptionId = id, Household = household };
        var sim = new Sims3.Gameplay.Actors.Sim { SimDescription = desc, Household = household,
            LotCurrent = new Sims3.Gameplay.Core.Lot { LotId = lot }, Position = new Sims3.SimIFace.Vector3(10, 0, 20) };
        desc.CreatedSim = sim;
        Sims3.Gameplay.CAS.SimDescription.All.Add(id, desc);
        Sims3.Gameplay.Core.LotManager.Actors.Add(sim);
        return sim;
    }
}
