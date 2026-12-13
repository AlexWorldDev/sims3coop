using Mono.Cecil;
using Mono.Cecil.Cil;

internal static partial class Program
{
    private static void ExpandBranches(MethodDefinition method)
    {
        // Cecil does not widen short branches after insertion. A real method can
        // cross the signed-byte jump limit even when the small fixture cannot.
        var longBranches = new Dictionary<Code, OpCode> {
            [Code.Br_S] = OpCodes.Br, [Code.Brfalse_S] = OpCodes.Brfalse, [Code.Brtrue_S] = OpCodes.Brtrue,
            [Code.Beq_S] = OpCodes.Beq, [Code.Bge_S] = OpCodes.Bge, [Code.Bge_Un_S] = OpCodes.Bge_Un,
            [Code.Bgt_S] = OpCodes.Bgt, [Code.Bgt_Un_S] = OpCodes.Bgt_Un, [Code.Ble_S] = OpCodes.Ble,
            [Code.Ble_Un_S] = OpCodes.Ble_Un, [Code.Blt_S] = OpCodes.Blt, [Code.Blt_Un_S] = OpCodes.Blt_Un,
            [Code.Bne_Un_S] = OpCodes.Bne_Un, [Code.Leave_S] = OpCodes.Leave };
        foreach (var instruction in method.Body.Instructions)
            if (longBranches.TryGetValue(instruction.OpCode.Code, out var opcode)) instruction.OpCode = opcode;
    }
    private static IEnumerable<TypeDefinition> Types(IEnumerable<TypeDefinition> roots)
    {
        foreach (var type in roots)
        {
            yield return type;
            foreach (var nested in Types(type.NestedTypes)) yield return nested;
        }
    }

    private static List<MethodDefinition> PatchPresentationAndExecution(ModuleDefinition module, TypeDefinition hook)
    {
        var patched = new List<MethodDefinition>();
        var runner = Find(module, "Sims3.Gameplay.Interactions.InteractionInstance", "RunInteraction", "System.Boolean");
        Inject(module, hook, runner, "Execute", null); patched.Add(runner);
        const string hud = "Sims3.Gameplay.UI.HudModel";
        foreach (var spec in new[] {
            new[] { "GetInteractionList", "System.Collections.Generic.List`1<Sims3.UI.Hud.IInteractionInstance>", "HudList" },
            new[] { "GetCurrentInteraction", "Sims3.UI.Hud.IInteractionInstance", "HudCurrent" },
            new[] { "IsInteractionCancellableByPlayer", "System.Boolean", "HudCanCancel", "System.UInt64" },
            new[] { "CancelInteraction", "System.Boolean", "HudCancel", "System.UInt64" },
            new[] { "IsNestedInteractionForCurrentPosture", "System.Boolean", "HudNested", "Sims3.UI.Hud.IInteractionInstance" } })
        {
            var method = Find(module, hud, spec[0], spec[1], spec.Skip(3).ToArray());
            HudQuery(module, hook, method, spec[2]);
            patched.Add(method);
        }
        // Inspect the actual IL rather than assuming a private queue runner's name.
        // Only zero-argument dispatches with a known stack shape are supported.
        var methods = Types(module.Types).SelectMany(t => t.Methods).Where(m => m.HasBody).ToArray();
        var executions = methods.SelectMany(m => m.Body.Instructions.Select(i => (m, i)))
            .Where(p => p.i.OpCode == OpCodes.Callvirt && p.i.Operand is MethodReference mr && mr.HasThis &&
                mr.DeclaringType.FullName == "Sims3.Gameplay.Interactions.InteractionInstance" && mr.Name == "Run" &&
                mr.Parameters.Count == 0 && mr.ReturnType.MetadataType == MetadataType.Boolean).ToArray();
        var alarms = methods.Where(m => m.DeclaringType.FullName == "Sims3.Gameplay.Utilities.AlarmManager")
            .SelectMany(m => m.Body.Instructions.Select(i => (m, i)))
            .Where(p => p.i.OpCode == OpCodes.Callvirt && p.i.Operand is MethodReference mr && mr.HasThis &&
                mr.Name == "Invoke" && mr.Parameters.Count == 0 && mr.ReturnType.MetadataType == MetadataType.Void &&
                mr.DeclaringType.FullName.Contains("Alarm") && mr.DeclaringType.Resolve()?.BaseType?.FullName == "System.MulticastDelegate").ToArray();
        if (executions.Length == 0 || alarms.Length == 0)
            throw new InvalidOperationException("Unsupported interaction execution or alarm callback dispatch IL");
        foreach (var (method, instruction) in executions) { Dispatch(module, hook, method, instruction, "Execute"); patched.Add(method); }
        foreach (var (method, instruction) in alarms) { Dispatch(module, hook, method, instruction, "Alarm"); patched.Add(method); }
        return patched;
    }

    private static void Dispatch(ModuleDefinition module, TypeDefinition hook, MethodDefinition method, Instruction original, string name)
    {
        var invoke = (MethodReference)original.Operand;
        var target = Instruction.Create(original.OpCode, invoke);
        var end = Instruction.Create(OpCodes.Nop);
        var gate = Gate(module, hook, name);
        var prefix = new List<Instruction> { Instruction.Create(OpCodes.Brfalse, target),
            Instruction.Create(OpCodes.Dup), Instruction.Create(OpCodes.Call, gate),
            Instruction.Create(OpCodes.Brtrue, target), Instruction.Create(OpCodes.Pop) };
        if (invoke.ReturnType.MetadataType == MetadataType.Boolean) prefix.Add(Instruction.Create(OpCodes.Ldc_I4_0));
        prefix.Add(Instruction.Create(OpCodes.Br, end)); prefix.Add(target); prefix.Add(end);
        // Preserve branch and exception-handler targets that point at the old call.
        original.OpCode = OpCodes.Ldsfld; original.Operand = hook.Fields.Single(f => f.Name == name);
        var cursor = original;
        foreach (var step in prefix) { method.Body.GetILProcessor().InsertAfter(cursor, step); cursor = step; }
        method.Body.MaxStackSize += 1;
    }

    private static void HudQuery(ModuleDefinition module, TypeDefinition hook, MethodDefinition target, string name)
    {
        var converter = new GenericInstanceType(new TypeReference("System", "Converter`2", module, module.TypeSystem.CoreLibrary));
        converter.GenericArguments.Add(module.TypeSystem.Object); converter.GenericArguments.Add(module.TypeSystem.Object);
        var definition = new TypeReference("System", "Converter`2", module, module.TypeSystem.CoreLibrary);
        var input = new GenericParameter("TInput", definition); var output = new GenericParameter("TOutput", definition);
        definition.GenericParameters.Add(input); definition.GenericParameters.Add(output);
        var invoke = new MethodReference("Invoke", output, converter) { HasThis = true };
        invoke.Parameters.Add(new ParameterDefinition(input));
        var callback = new FieldDefinition(name, FieldAttributes.Public | FieldAttributes.Static, converter); hook.Fields.Add(callback);
        var first = target.Body.Instructions[0];
        var resume = Instruction.Create(OpCodes.Nop);
        var steps = new List<Instruction> { Instruction.Create(OpCodes.Ldsfld, callback), Instruction.Create(OpCodes.Brfalse, resume),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, Gate(module, hook, "Hud")), Instruction.Create(OpCodes.Brfalse, resume),
            Instruction.Create(OpCodes.Ldsfld, callback) };
        if (target.Parameters.Count == 0) steps.Add(Instruction.Create(OpCodes.Ldarg_0));
        else
        {
            steps.Add(Instruction.Create(OpCodes.Ldarg, target.Parameters[0]));
            if (target.Parameters[0].ParameterType.IsValueType) steps.Add(Instruction.Create(OpCodes.Box, target.Parameters[0].ParameterType));
        }
        steps.Add(Instruction.Create(OpCodes.Callvirt, invoke));
        steps.Add(Instruction.Create(target.ReturnType.IsValueType ? OpCodes.Unbox_Any : OpCodes.Castclass, target.ReturnType));
        steps.Add(Instruction.Create(OpCodes.Ret));
        steps.Add(resume);
        foreach (var step in steps) target.Body.GetILProcessor().InsertBefore(first, step);
        target.Body.MaxStackSize = Math.Max(2, target.Body.MaxStackSize);
    }
}
