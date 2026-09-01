package metafor
//Refactored with Claude

import (
	"errors"
	"go/ast"
	"go/token"
	"strings"

	"github.com/blueprint-uservices/blueprint/plugins/golang/goparser"
)

type DownstreamCall struct {
	ServiceName  string
	MethodName   string
	BlockingType string
}

var (
	BLOCKED_WAIT      = "BLOCKED_WAIT"
	UNBLOCKED_NO_WAIT = "UNBLOCKED_NO_WAIT"
	UNBLOCKED_WAIT    = "UNBLOCKED_WAIT"
)

// Returns the list of all downstream calls made by the method body of the struct.
// @param fields: Map of all fields and its parsed information
// @param body: Method body in go ast form
// @param receiver: Information of the receiver for the method implementation
//
// Three call patterns are recognized:
//
	// (1) BLOCKED_WAIT -- a synchronous call, blocks until it returns.
//	func (a *ServiceA) Foo(ctx context.Context) error {
//	    return a.serviceB.Bar(ctx)
//	}
//
	// (2) UNBLOCKED_NO_WAIT -- fired directly in a `go` statement and
	// never waited for; the caller moves on immediately and never learns
	// whether/when it finished.
//	func (a *ServiceA) Foo(ctx context.Context) error {
//	    go a.serviceB.Bar(ctx)
//	    return nil
//	}
//
	// (3) UNBLOCKED_WAIT -- fired inside a `go func(){...}()` closure that
	// is fanned out via a sync.WaitGroup and later waited on with Wait();
	// the call doesn't block when issued, but the method does eventually
	// wait for it to finish before returning.
//	func (a *ServiceA) Foo(ctx context.Context) error {
//	    var wg sync.WaitGroup
//	    wg.Add(1)
//	    go func() {
//	        defer wg.Done()
//	        a.serviceB.Bar(ctx)
//	    }()
//	    wg.Wait()
//	    return nil
//	}
//
// Output for (1): []DownstreamCall{{ServiceName: "ServiceB", MethodName: "Bar", BlockingType: BLOCKED_WAIT}}
func FindDownstreamCalls(fields map[string]*goparser.ParsedField, body *ast.BlockStmt, receiver *ast.FieldList) ([]DownstreamCall, error) {
	if receiver == nil {
		return []DownstreamCall{}, nil
	}
	if body == nil || fields == nil {
		return []DownstreamCall{}, errors.New("field and body cannot be nil")
	}
	if len(receiver.List) == 0 || len(receiver.List[0].Names) == 0 {
		return []DownstreamCall{}, nil
	}

	// WaitGroup variables declared anywhere in this method -- needed to
	// recognize the wg.Add / go func(){ defer wg.Done(); ... }() / wg.Wait()
	// fan-out/fan-in pattern handled below.
	wgNames := waitGroupVarNames(body)

	c := &downstreamCallCollector{
		fields:             fields,
		receiverIdentifier: receiver.List[0].Names[0].Name,
		wgNames:            wgNames,
		funcBody:           body,
	}
	c.walk(body)
	return c.calls, nil
}

// downstreamCallCollector walks a method body looking for calls into the
// receiver's own struct fields (i.e. downstream service dependencies),
// tracking enough context (are we inside a `go` statement? is that
// goroutine waited for via a WaitGroup?) to classify each one correctly.
//
// This can't be done with a single flat ast.Inspect callback: a call
// nested inside a `go func(){...}()` closure is a *ast.CallExpr just like
// any other, so a context-free walk would misclassify it as a plain
// synchronous (BLOCKED_WAIT) call. Instead, walk takes over the whole
// subtree whenever it finds a *ast.GoStmt (returning false so the ordinary
// CallExpr case never independently re-visits, and misclassifies, anything
// inside it) and re-dispatches into that subtree with goroutine-aware
// rules.
type downstreamCallCollector struct {
	fields             map[string]*goparser.ParsedField
	receiverIdentifier string
	wgNames            map[string]bool
	funcBody           *ast.BlockStmt // the whole enclosing method body, needed to look for a later Wait() call
	calls              []DownstreamCall
}

func (c *downstreamCallCollector) walk(n ast.Node) {
	ast.Inspect(n, func(n ast.Node) bool {
		switch decl := n.(type) {
		case *ast.CallExpr:
			if dc, ok := c.matchDownstreamCall(decl); ok {
				dc.BlockingType = BLOCKED_WAIT
				c.calls = append(c.calls, dc)
				return false
			}
		case *ast.GoStmt:
			c.handleGoStmt(decl)
			return false
		}
		return true
	})
}

// handleGoStmt classifies any downstream call(s) launched by a `go`
// statement, covering both:
//   - go a.serviceB.Bar(ctx)             -- direct call, always UNBLOCKED_NO_WAIT
//   - go func(){ ... a.serviceB.Bar(ctx) ... }() -- closure; UNBLOCKED_WAIT if
//     it's part of a WaitGroup fan-out/fan-in this method waits on,
//     otherwise UNBLOCKED_NO_WAIT
func (c *downstreamCallCollector) handleGoStmt(stmt *ast.GoStmt) {
	if dc, ok := c.matchDownstreamCall(stmt.Call); ok {
		dc.BlockingType = UNBLOCKED_NO_WAIT
		c.calls = append(c.calls, dc)
		return
	}

	lit, ok := stmt.Call.Fun.(*ast.FuncLit)
	if !ok {
		return
	}

	blockingType := UNBLOCKED_NO_WAIT
	if wgName := goroutineWaitGroupName(lit, c.wgNames); wgName != "" &&
		bodyCallsWaitAfter(c.funcBody, wgName, stmt.End()) {
		blockingType = UNBLOCKED_WAIT
	}

	inner := &downstreamCallCollector{
		fields:             c.fields,
		receiverIdentifier: c.receiverIdentifier,
		wgNames:            c.wgNames,
		funcBody:           c.funcBody,
	}
	inner.walk(lit.Body)
	for i := range inner.calls {
		inner.calls[i].BlockingType = blockingType
	}
	c.calls = append(c.calls, inner.calls...)
}

// matchDownstreamCall reports whether call is of the form
// [receiver].[field].[method](...) -- i.e. a call from this method's own
// receiver into one of its struct fields, which is what makes it a
// downstream service dependency rather than an arbitrary function call.
func (c *downstreamCallCollector) matchDownstreamCall(call *ast.CallExpr) (DownstreamCall, bool) {
	methodCall, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return DownstreamCall{}, false
	}
	fieldSelector, ok := methodCall.X.(*ast.SelectorExpr)
	if !ok {
		return DownstreamCall{}, false
	}
	receiver, ok := fieldSelector.X.(*ast.Ident)
	if !ok || receiver.Name != c.receiverIdentifier {
		return DownstreamCall{}, false
	}
	field, ok := c.fields[fieldSelector.Sel.Name]
	if !ok {
		// Not one of the receiver's known injected dependencies -- e.g. a
		// selector chain that just happens to share the receiver's name --
		// so this isn't a downstream call.
		return DownstreamCall{}, false
	}
	typeName := strings.Split(field.GetType(), ".")
	return DownstreamCall{
		ServiceName: typeName[len(typeName)-1],
		MethodName:  methodCall.Sel.Name,
	}, true
}

// waitGroupVarNames finds every variable of type sync.WaitGroup (or
// *sync.WaitGroup) declared anywhere in body, however it was declared:
//
//	var wg sync.WaitGroup
//	wg := sync.WaitGroup{}
//	wg := &sync.WaitGroup{}
func waitGroupVarNames(body *ast.BlockStmt) map[string]bool {
	names := map[string]bool{}
	ast.Inspect(body, func(n ast.Node) bool {
		switch d := n.(type) {
		case *ast.ValueSpec:
			if isSyncWaitGroupType(d.Type) {
				for _, name := range d.Names {
					names[name.Name] = true
				}
			}
		case *ast.AssignStmt:
			for i, rhs := range d.Rhs {
				if i >= len(d.Lhs) {
					break
				}
				lhsIdent, ok := d.Lhs[i].(*ast.Ident)
				if !ok || !isSyncWaitGroupValue(rhs) {
					continue
				}
				names[lhsIdent.Name] = true
			}
		}
		return true
	})
	return names
}

func isSyncWaitGroupType(expr ast.Expr) bool {
	switch t := expr.(type) {
	case *ast.SelectorExpr:
		pkgIdent, ok := t.X.(*ast.Ident)
		return ok && pkgIdent.Name == "sync" && t.Sel.Name == "WaitGroup"
	case *ast.StarExpr:
		return isSyncWaitGroupType(t.X)
	}
	return false
}

func isSyncWaitGroupValue(expr ast.Expr) bool {
	switch e := expr.(type) {
	case *ast.CompositeLit:
		return isSyncWaitGroupType(e.Type)
	case *ast.UnaryExpr:
		if e.Op == token.AND {
			return isSyncWaitGroupValue(e.X)
		}
	}
	return false
}

// goroutineWaitGroupName returns the name of the WaitGroup variable (from
// wgNames) that lit's body calls .Done() on -- deferred or not -- or ""
// if it doesn't call Done() on any of them.
func goroutineWaitGroupName(lit *ast.FuncLit, wgNames map[string]bool) string {
	var wgName string
	ast.Inspect(lit.Body, func(n ast.Node) bool {
		if wgName != "" {
			return false
		}
		call, ok := n.(*ast.CallExpr)
		if !ok {
			return true
		}
		sel, ok := call.Fun.(*ast.SelectorExpr)
		if !ok || sel.Sel.Name != "Done" {
			return true
		}
		ident, ok := sel.X.(*ast.Ident)
		if !ok || !wgNames[ident.Name] {
			return true
		}
		wgName = ident.Name
		return false
	})
	return wgName
}

// bodyCallsWaitAfter reports whether wgName.Wait() is called anywhere in
// body at a source position after `after`. This is a source-position
// heuristic, not full control-flow analysis: it assumes the idiomatic,
// straight-line style of this pattern (goroutines launched, then Wait()
// called once they're all in flight), which covers the common case without
// requiring a full CFG.
func bodyCallsWaitAfter(body *ast.BlockStmt, wgName string, after token.Pos) bool {
	found := false
	ast.Inspect(body, func(n ast.Node) bool {
		if found {
			return false
		}
		call, ok := n.(*ast.CallExpr)
		if !ok {
			return true
		}
		sel, ok := call.Fun.(*ast.SelectorExpr)
		if !ok || sel.Sel.Name != "Wait" {
			return true
		}
		ident, ok := sel.X.(*ast.Ident)
		if !ok || ident.Name != wgName {
			return true
		}
		if call.Pos() > after {
			found = true
			return false
		}
		return true
	})
	return found
}

// https://github.com/Blueprint-uServices/blueprint/compare/main...workflow_method_impls